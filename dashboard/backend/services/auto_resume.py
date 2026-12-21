"""Server-owned, bounded permission to retry a provider wait. No credentials."""
import re

from core.v4.design_review import digest, encode


WAITING = ('quota_waiting', 'rate_waiting')
DELAYS = {'quota': (900, 1800, 3600), 'rate': (60, 120, 240)}
MAX_SECONDS = 253402300799  # last UTC second representable in year 9999


def init_schema(db):
    # Additive migration: no existing job acquires a grant, including approved jobs.
    db.execute('''CREATE TABLE IF NOT EXISTS job_resume_grants (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id), binding TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 3),
        resume_at INTEGER, wait_digest TEXT, thread_id TEXT)''')
    db.execute('''CREATE INDEX IF NOT EXISTS idx_resume_due ON job_resume_grants(resume_at)''')
    # Revoke in the same write as the control request or terminal transition,
    # including bulk crash recovery. No caller has to remember a second commit.
    db.execute('''CREATE TRIGGER IF NOT EXISTS revoke_job_resume AFTER UPDATE OF status ON jobs
        WHEN NEW.status NOT IN ('approved','developing','verifying','building','testing','repairing',
                                'quota_waiting','rate_waiting')
        BEGIN DELETE FROM job_resume_grants WHERE job_id=NEW.id; END''')


def binding(db, job_id):
    # First start may precede creation of the workspace. Its only legal ID is
    # the job ID; a scheduled retry additionally requires an exact attachment.
    row = db.execute('''SELECT j.id,j.created_at,j.requirement,j.plan,
                            a.policy,a.source_sha256,r.source_sha256,r.approved_version,
                            r.approved_sha256,r.approved_at,v.previewed_at
                     FROM jobs j LEFT JOIN acceptance_pins a ON a.job_id=j.id
                     LEFT JOIN design_reviews r ON r.job_id=j.id
                     LEFT JOIN design_versions v ON v.job_id=j.id AND v.version=r.approved_version
                     WHERE j.id=?''', (job_id,)).fetchone()
    if not row:
        raise ValueError('任务不存在')
    return digest(encode(list(row)))


def revoke(db, job_id):
    db.execute('DELETE FROM job_resume_grants WHERE job_id=?', (job_id,))


def authorize(db, job_id, enabled):
    revoke(db, job_id)
    if enabled:
        db.execute('INSERT INTO job_resume_grants(job_id,binding) VALUES(?,?)',
                   (job_id, binding(db, job_id)))


def valid_seconds(value):
    return type(value) is int and 0 <= value <= MAX_SECONDS


def wait_fields(status, value, plan):
    """Invalid metadata may never turn an explicit deadline into an early retry."""
    reason = status.removesuffix('_waiting')
    default = dict(reason=reason, provider='unknown', retry_at=None, task_id=None)
    if not isinstance(value, dict) or not default.keys() <= value.keys():
        return default, False
    provider, retry, task = value['provider'], value['retry_at'], value['task_id']
    if value['reason'] != reason or provider not in ('codex', 'openrouter', 'unknown'):
        return default, False
    if retry is not None and not valid_seconds(retry):
        return default, False
    if task is not None:
        tasks = plan.get('tasks') if isinstance(plan, dict) else None
        if (not isinstance(task, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task)
                or not isinstance(tasks, list)
                or not any(isinstance(t, dict) and t.get('id') == task for t in tasks)):
            return dict(default, provider=provider, retry_at=retry), False
    return dict(reason=reason, provider=provider, retry_at=retry, task_id=task), True


def _wait_digest(row, attempts, due):
    return digest(encode([row['id'], row['status'], row['updated_at'], row['result'], attempts, due]))


def schedule(db, job_id, result, now):
    row = db.execute('''SELECT j.id,j.status,j.project_id,j.updated_at,j.result,g.*
                        FROM jobs j JOIN job_resume_grants g ON g.job_id=j.id WHERE j.id=?''',
                     (job_id,)).fetchone()
    if not row:  # Never grant here. A concurrent pause or cancel also deletes the grant.
        return
    attempts, wait, thread = row['attempts'], result['wait'], result.get('thread_id')
    delays = DELAYS[wait['reason']]
    if (row['status'] not in WAITING or row['project_id'] != job_id
            or not thread or row['thread_id'] not in (None, thread)
            or type(attempts) is not int or not 0 <= attempts < len(delays)
            or row['resume_at'] is not None or row['binding'] != binding(db, job_id)):
        revoke(db, job_id)
        return
    due = wait['retry_at']
    if due is None or due <= now:
        due = now + delays[attempts]
    db.execute('UPDATE job_resume_grants SET resume_at=?,wait_digest=?,thread_id=? WHERE job_id=?',
               (due, _wait_digest(row, attempts, due), thread, job_id))


def check_due(db, row, now):
    due, attempts = row['resume_at'], row['attempts']
    if (row['project_id'] != row['id'] or not valid_seconds(due) or due > now
            or type(attempts) is not int or not 0 <= attempts < 3
            or row['wait_digest'] != _wait_digest(row, attempts, due)
            or row['binding'] != binding(db, row['id'])):
        raise ValueError('自动继续授权已失效')
