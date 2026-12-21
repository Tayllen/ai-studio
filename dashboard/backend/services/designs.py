"""Durable review barrier; the Web and Worker share the existing jobs transaction."""
import json
from datetime import datetime

from core.v4.design_review import approved_record, digest, encode
from dashboard.backend.services import auto_resume


class ReviewConflict(ValueError):
    """Never expose model output, HTML, feedback or raw DB errors on public routes."""


def _now():
    return datetime.now().astimezone().isoformat()


def init_schema(conn):
    # Keep the new-policy pin outside model JSON. No migration or updates to historical jobs.
    conn.execute('''CREATE TABLE IF NOT EXISTS acceptance_pins (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id), policy TEXT NOT NULL, source_sha256 TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS design_reviews (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id), source_sha256 TEXT NOT NULL,
        pending_feedback TEXT NOT NULL DEFAULT '', approved_version INTEGER,
        approved_sha256 TEXT, approved_at TEXT)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS design_versions (
        job_id TEXT NOT NULL REFERENCES design_reviews(job_id), version INTEGER NOT NULL,
        document TEXT NOT NULL, feedback TEXT NOT NULL, sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL, previewed_at TEXT, PRIMARY KEY(job_id,version))''')


def source_digest(job_id, requirement, plan):
    return digest(encode([job_id, requirement, plan]))


def check_acceptance(conn, job_id, plan, requirement):
    from core.v4.acceptance_planning import validate_review
    pin = conn.execute('SELECT policy,source_sha256 FROM acceptance_pins WHERE job_id=?', (job_id,)).fetchone()
    payload = {k: v for k, v in plan.items() if k != SOURCE_KEY}
    try:
        validate_review(payload, requirement, mandatory=pin is not None)
        if pin and (pin['policy'] != payload['acceptance_policy'] or
                    pin['source_sha256'] != source_digest(job_id, requirement, payload)):
            raise ValueError('changed plan')
    except (KeyError, AttributeError, ValueError, TypeError, RecursionError, OverflowError):
        raise ReviewConflict('验收规划与原文或已保存版本不一致') from None


def register(conn, job_id, plan):
    if plan.get('design_review'):
        row = conn.execute('SELECT requirement,status FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row['status'] == 'awaiting_approval':
            conn.execute('INSERT INTO design_reviews(job_id,source_sha256) VALUES (?,?)',
                         (job_id, source_digest(job_id, row['requirement'], plan)))


def _bound(conn, job_id, *, status=None):
    row = conn.execute('''SELECT j.status,j.plan,j.requirement,r.* FROM jobs j
        JOIN design_reviews r ON j.id=r.job_id WHERE j.id=?''', (job_id,)).fetchone()
    if not row or (status and row['status'] != status):
        raise ReviewConflict('非预期的设计状态')
    plan = json.loads(row['plan'])
    if (not isinstance(plan, dict) or plan.get('design_review') != {'enabled': True}
            or plan['design_review']['enabled'] is not True or
            source_digest(job_id, row['requirement'], plan) != row['source_sha256']):
        raise ReviewConflict('设计任务的方案或需求已变化')
    check_acceptance(conn, job_id, plan, row['requirement'])
    return row


# Server-only metadata on non-visual jobs. Never expose it to the model,
# project files or API. No schema migration or rewrite of existing queues.
SOURCE_KEY = '_dashboard_start_sha256'


def next_status(conn, job_id, *, pin=False):
    """Decide the next *unauthorized* stage. Only start() may enqueue development."""
    row = conn.execute('SELECT requirement, plan FROM jobs WHERE id=?', (job_id,)).fetchone()
    if row is None or row['plan'] is None:
        return 'queued'
    plan = json.loads(row['plan'])
    if not isinstance(plan, dict) or not isinstance(plan.get('tasks'), list) or not row['requirement'].strip():
        raise ReviewConflict('无效的开发方案')
    check_acceptance(conn, job_id, plan, row['requirement'])
    if 'design_review' in plan:
        return 'awaiting_start' if _bound(conn, job_id)['approved_version'] else 'design_queued'
    if (conn.execute('SELECT 1 FROM design_reviews WHERE job_id=?', (job_id,)).fetchone()
            or conn.execute('SELECT 1 FROM design_versions WHERE job_id=?', (job_id,)).fetchone()):
        raise ReviewConflict('缺少设计审核标记')
    recorded = plan.pop(SOURCE_KEY, None)
    expected = source_digest(job_id, row['requirement'], plan)
    if recorded is None and pin:  # legacy, before the first explicit start
        plan[SOURCE_KEY] = expected
        conn.execute('UPDATE jobs SET plan=? WHERE id=?', (encode(plan), job_id))
    elif recorded is not None and recorded != expected:
        raise ReviewConflict('方案或需求已变化')
    return 'awaiting_start'


def index(store):
    with store.connect() as conn:
        conn.execute('BEGIN')
        rows = conn.execute('''SELECT j.id,j.title,j.status,j.updated_at,r.approved_version
             FROM jobs j JOIN design_reviews r ON j.id=r.job_id
             WHERE j.status!='awaiting_approval'
             ORDER BY CASE WHEN j.status='awaiting_design' THEN 0 ELSE 1 END,j.updated_at DESC LIMIT 200''')
        return [dict(row, versions=[dict(v) for v in conn.execute('''SELECT version,sha256,created_at
            FROM design_versions WHERE job_id=? ORDER BY version DESC''', (row['id'],))]) for row in rows]


def _hash(source, number, document, feedback):
    from core.v4.design_document import render_design
    # Pin both the model data and the actual default rendition seen by the reviewer.
    html = render_design(document)
    return digest(encode([source, number, document, feedback, digest(html)]))


def _read(conn, review, version=None, sha256=None):
    params = (review['job_id'],)
    clause = 'ORDER BY version DESC LIMIT 1'
    if version is not None:
        params += (version,)
        clause = 'AND version=?'
    row = conn.execute('SELECT * FROM design_versions WHERE job_id=? ' + clause, params).fetchone()
    if row is None:
        raise ReviewConflict('找不到设计版本')
    doc = json.loads(row['document'])
    if ((sha256 is not None and sha256 != row['sha256']) or
            _hash(review['source_sha256'], row['version'], doc, row['feedback']) != row['sha256']):
        raise ReviewConflict('设计版本内容校验失败')
    return dict(row, document=doc)


def generation_input(store, job):
    from core.v4.design_document import expand_design
    with store.connect() as conn:
        conn.execute('BEGIN')
        r = _bound(conn, job['id'], status='designing')
        if r['approved_version'] or source_digest(job['id'], job['requirement'], job['plan']) != r['source_sha256']:
            raise ReviewConflict('无效的生成任务')
        previous = _read(conn, r) if r['pending_feedback'] else None
        return {'previous': expand_design(previous['document']) if previous else None, 'feedback': r['pending_feedback'],
                'version': previous['version'] + 1 if previous else 1, 'source': r['source_sha256']}


def publish(store, job_id, request, document):
    from core.v4.design_document import validate_design
    document = validate_design(document)
    version, feedback = request['version'], request['feedback']
    stamp = _now()
    sha = _hash(request['source'], version, document, feedback)
    with store.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        r = _bound(conn, job_id)
        if r['status'] == 'cancel_requested':
            conn.execute("UPDATE jobs SET status='cancelled', updated_at=? WHERE id=?", (stamp, job_id))
            return False
        last = conn.execute('SELECT COALESCE(MAX(version),0) FROM design_versions WHERE job_id=?',
                            (job_id,)).fetchone()[0]
        if (r['status'] != 'designing' or r['approved_version'] or r['pending_feedback'] != feedback
                or last + 1 != version or r['source_sha256'] != request['source']):
            raise ReviewConflict('设计任务已改变')
        conn.execute('''INSERT INTO design_versions(job_id,version,document,feedback,sha256,created_at)
            VALUES(?,?,?,?,?,?)''', (job_id, version, encode(document), feedback, sha, stamp))
        conn.execute("UPDATE design_reviews SET pending_feedback='' WHERE job_id=?", (job_id,))
        conn.execute("UPDATE jobs SET status='awaiting_design',updated_at=? WHERE id=?", (stamp, job_id))
        return True


def preview(store, job_id, version, page=None, *, sha256=None, mark_seen=True):
    from core.v4.design_document import expand_design, render_design
    with store.connect() as conn:
        conn.execute('BEGIN IMMEDIATE' if mark_seen else 'BEGIN')
        r = _bound(conn, job_id)
        item = _read(conn, r, version, sha256)
        stored = item['document']
        doc = expand_design(stored)
        html = render_design(stored, page)
        storage = dict(compressed='codec' in stored, stored_bytes=len(encode(stored).encode()),
                       expanded_bytes=len(encode(doc).encode()))
        if mark_seen and not item['previewed_at']:
            conn.execute('UPDATE design_versions SET previewed_at=? WHERE job_id=? AND version=?',
                         (_now(), job_id, version))
        return dict(version=version, sha256=item['sha256'], summary=doc['summary'], feedback=item['feedback'], storage=storage,
                    html=html, screens=[{'id': s['id'], 'title': s['title']} for s in doc['screens']],
                    page=page or doc['screens'][0]['id'])


def decide(store, job_id, version, sha256, *, feedback=None):
    if feedback is not None:
        feedback = feedback.strip()
        if not (1 <= len(feedback) <= 2000) or '\x00' in feedback:
            raise ValueError('修改意见须为1至2000字')
    with store.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        r = _bound(conn, job_id, status='awaiting_design')
        latest = _read(conn, r, sha256=sha256)
        if r['approved_version'] or version != latest['version'] or not latest['previewed_at']:
            raise ReviewConflict('必须先预览当前版本')
        stamp = _now()
        if feedback is None:
            conn.execute('''UPDATE design_reviews SET approved_version=?,approved_sha256=?,approved_at=?
                            WHERE job_id=?''', (version, sha256, stamp, job_id))
            status = 'awaiting_start'
        else:
            conn.execute('UPDATE design_reviews SET pending_feedback=? WHERE job_id=?', (feedback, job_id))
            status = 'design_queued'
        conn.execute('UPDATE jobs SET status=?,updated_at=? WHERE id=?', (status, stamp, job_id))
        return {'id': job_id, 'status': status}


def verified_design(conn, job, *, starting=False, resuming=False):
    """Recheck the exact input and latest preview at each authorization boundary."""
    job_id = job['id']
    if next_status(conn, job_id) != 'awaiting_start':
        raise ReviewConflict('方案或设计未确认')
    row = conn.execute('SELECT status,plan,requirement,project_id FROM jobs WHERE id=?', (job_id,)).fetchone()
    states = ('awaiting_start',) if starting else ('developing', 'pause_requested', 'cancel_requested')
    if resuming:
        states = auto_resume.WAITING
    plan = json.loads(row['plan'])
    recorded = plan.pop(SOURCE_KEY, None)
    if (row['status'] not in states or row['project_id'] not in (None, job_id)
            or (job.get('auto_thread') and row['project_id'] != job_id)
            or row['requirement'] != job['requirement'] or plan != job['plan']):
        raise ReviewConflict('执行方案已改变')
    if 'design_review' not in plan:
        if (starting or resuming) and not recorded:
            raise ReviewConflict('方案尚未绑定')
        return None
    r = _bound(conn, job_id)
    if not r['approved_at'] or not r['approved_sha256'] or r['pending_feedback']:
        raise ReviewConflict('设计审批记录不匹配')
    item = _read(conn, r, sha256=r['approved_sha256'])
    if item['version'] != r['approved_version'] or not item['previewed_at']:
        raise ReviewConflict('已确认的版本已改变')
    return item


def approved_job(store, job):
    """Last check before even creating the project directory; no feedback in the project."""
    with store.connect() as conn:
        conn.execute('BEGIN')
        item = verified_design(conn, job)
        if job.get('auto_resume'):
            grant = conn.execute('SELECT binding,thread_id FROM job_resume_grants WHERE job_id=?', (job['id'],)).fetchone()
            if (not grant or grant['binding'] != auto_resume.binding(conn, job['id'])
                    or grant['thread_id'] != job.get('auto_thread')):
                raise ReviewConflict('自动继续授权已变化')
        if item is None:
            return job
        marker, text = approved_record(item['version'], item['sha256'], item['document'])
        return dict(job, plan=dict(job['plan'], design_review=marker), approved_design=text)
