import json
import re
import sqlite3
import time
import uuid

from datetime import datetime
from contextlib import contextmanager

from dashboard.backend.settings import DASHBOARD_ROOT
from dashboard.backend.services import auto_resume as grants, designs
from dashboard.backend.services.planning_activity import read_activity
from providers.failures import MESSAGES
from core.v4.design_review import tag_plan


DB_PATH = DASHBOARD_ROOT / "runtime/jobs.db"

from core.v4.system_config import load_config

MAX_QUEUED_JOBS = load_config()["MAX_QUEUED_JOBS"]


def now():

    return datetime.now().astimezone().isoformat()


def public_stages(value):
    """Project only the stage contract, never diagnostics or nested task records."""
    def identifiers(items):
        return (isinstance(items, list) and len(items) <= 100
                and all(isinstance(s, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', s) for s in items))

    if not isinstance(value, dict):
        return None
    groups, blockers = value.get('groups'), value.get('blockers')
    if not isinstance(groups, list) or not 1 <= len(groups) <= 4:
        return None
    if not identifiers(blockers) or not set(blockers) <= {'mini_program', 'native', 'device'}:
        return None
    output = {'groups': [], 'blockers': blockers}
    seen = set()
    for group in groups:
        if not isinstance(group, dict) or group.get('id') not in ('base', 'mini_program', 'app', 'integration'):
            return None
        row = {'id': group['id']}
        for key in ('tasks', 'done', 'waiting'):
            items = group.get(key)
            if not identifiers(items):
                return None
            row[key] = items
        tasks, done, waiting = (set(row[k]) for k in ('tasks', 'done', 'waiting'))
        if (not tasks or seen & tasks or len(seen) + len(tasks) > 100 or done & waiting
                or not (done | waiting) <= tasks or any(g['id'] == row['id'] for g in output['groups'])
                or any(len(set(row[k])) != len(row[k]) for k in ('tasks', 'done', 'waiting'))):
            return None
        seen.update(tasks)
        output['groups'].append(row)
    check = value.get('check')
    if check is not None:
        if (not isinstance(check, dict) or check.get('status') not in
                ('passed', 'failed', 'environment_unavailable', 'verification_incomplete', 'not_run')
                or any(type(check.get(k)) is not int or not 0 <= check[k] <= 1_000_000 for k in ('builds', 'tests'))
                or (check['status'] == 'passed' and not (check['builds'] and check['tests']))):
            return None
        output['check'] = {k: check[k] for k in ('status', 'builds', 'tests')}
    return output


def _wait_result(status, result, plan, project_id):
    """Allowlist the whole waiting envelope, not just its nested reason."""
    result = result if isinstance(result, dict) else {}
    wait, valid = grants.wait_fields(status, result.get('wait'), plan)
    clean = dict(status=status, success=False, wait=wait)
    if project_id is not None:
        clean['project_id'] = project_id
    thread = result.get('thread_id')
    if isinstance(thread, str) and re.fullmatch('[0-9a-f]{32}', thread):
        clean['thread_id'] = thread
    stages = public_stages(result.get('stages'))
    if stages is not None:
        clean['stages'] = stages
    return clean, valid and result.get('project_id', project_id) == project_id


class JobStore:

    def __init__(self, db_path=None):

        self.db_path = db_path or DB_PATH

        self.db_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.init_db()

    @contextmanager
    def connect(self):

        conn = sqlite3.connect(
            self.db_path,
            timeout=15,
        )

        conn.row_factory = sqlite3.Row

        conn.execute("PRAGMA busy_timeout=15000")

        try:

            yield conn

            conn.commit()

        except BaseException:

            conn.rollback()

            raise

        finally:

            conn.close()

    def init_db(self):

        with self.connect() as conn:

            conn.execute("PRAGMA journal_mode=WAL")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    requirement TEXT NOT NULL,
                    status TEXT NOT NULL,
                    project_id TEXT,
                    plan TEXT,
                    result TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            designs.init_schema(conn)
            grants.init_schema(conn)

            conn.execute("""
                CREATE INDEX IF NOT EXISTS
                idx_jobs_status
                ON jobs(status)
            """)

    def decode(self, row):

        if row is None:
            return None

        data = dict(row)
        data['auto_resume'] = bool(data.get('auto_resume'))
        if not data['auto_resume'] or not grants.valid_seconds(data.get('resume_at')):
            data['resume_at'] = None

        for field in ("plan", "result"):

            if data[field]:

                data[field] = json.loads(data[field])

        if isinstance(data['plan'], dict):
            data['plan'].pop(designs.SOURCE_KEY, None)
        result = data['result']
        if data['status'] in grants.WAITING:
            data['result'], _ = _wait_result(data['status'], result, data['plan'], data['project_id'])
        elif isinstance(result, dict):
            result.pop('wait', None)
            stages = public_stages(result.pop('stages', None))
            if stages is not None:
                result['stages'] = stages
        return data

    def submit(self, title, requirement):

        title = title.strip()

        requirement = requirement.strip()

        if not title or len(title) > 120:

            raise ValueError("项目名称长度无效")

        if not requirement or len(requirement) > 30000:

            raise ValueError("项目需求长度无效")

        job_id = "job_" + uuid.uuid4().hex[:16]

        timestamp = now()

        with self.connect() as conn:

            conn.execute("BEGIN IMMEDIATE")

            count = conn.execute("""
                SELECT COUNT(*) FROM jobs
                WHERE status IN (
                    'queued',
                    'awaiting_approval', 'design_queued', 'awaiting_design', 'awaiting_start',
                    'approved'
                )
            """).fetchone()[0]

            if count >= MAX_QUEUED_JOBS:

                raise RuntimeError("项目等待队列已满")

            conn.execute("""
                INSERT INTO jobs (
                    id, title, requirement,
                    status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                job_id,
                title,
                requirement,
                "queued",
                timestamp,
                timestamp,
            ))

        return self.get(job_id)

    def get(self, job_id):

        with self.connect() as conn:
            return self._get(conn, job_id)

    def _get(self, conn, job_id):
        row = conn.execute("""
            SELECT j.*, g.job_id IS NOT NULL AS auto_resume, g.resume_at
            FROM jobs j LEFT JOIN job_resume_grants g ON g.job_id=j.id WHERE j.id=?
        """, (job_id,)).fetchone()
        return self.decode(row)

    def list(self):

        with self.connect() as conn:

            rows = conn.execute("""
                SELECT
                    id, title, status, project_id,
                    created_at, updated_at
                FROM jobs
                ORDER BY created_at DESC
                LIMIT 200
            """).fetchall()

            return [dict(row) for row in rows]

    def list_for_monitor(self):
        """Recent history plus every unfinished job, in one consistent snapshot."""
        with self.connect() as conn:
            rows = conn.execute("""
                SELECT id, title, status, project_id, created_at, updated_at,
                       g.job_id IS NOT NULL AS auto_resume, g.resume_at,
                       plan IS NOT NULL AS has_plan,
                       CASE WHEN status = 'failed' THEN CASE
                           WHEN error = ? THEN 'planning_deadline'
                           WHEN error = ? THEN 'planning_output_limit'
                           WHEN instr(error, '模型请求超时') > 0 THEN 'timeout'
                       END END AS failure_kind
                FROM jobs LEFT JOIN job_resume_grants g ON g.job_id=jobs.id
                WHERE status NOT IN ('completed', 'failed', 'cancelled', 'interrupted')
                   OR jobs.rowid IN (
                       SELECT rowid FROM jobs
                       ORDER BY created_at DESC, rowid DESC LIMIT 200
                   )
                ORDER BY created_at DESC, jobs.rowid DESC
            """, ('Codex · ' + MESSAGES['provider_plan_timeout'],
                  'Codex · ' + MESSAGES['provider_plan_limit']))
            result = [dict(row, has_plan=bool(row['has_plan'])) for row in rows]
        for row in result:
            if row['status'] in grants.WAITING:
                row['auto_resume'] = bool(row['auto_resume'])
                if not grants.valid_seconds(row['resume_at']):
                    row['resume_at'] = None
            else:
                del row['auto_resume'], row['resume_at']
            if row['status'] == 'planning':
                activity = read_activity(self.db_path, row)
                if activity is not None:
                    row['planning_call'] = activity
        return result

    def claim_next(self):

        with self.connect() as conn:

            conn.execute("BEGIN IMMEDIATE")

            active = conn.execute("""
                SELECT COUNT(*) FROM jobs
                WHERE status IN (
                    'planning', 'designing',
                    'developing',
                    'building',
                    'testing',
                    'repairing',
                    'delivering', 'verifying', 'pause_requested', 'cancel_requested'
                )
            """).fetchone()[0]

            if active:

                return None

            row = conn.execute("""
                SELECT * FROM jobs
                WHERE status IN ('approved', 'design_queued', 'queued')
                ORDER BY
                    CASE status
                        WHEN 'approved' THEN 0
                        ELSE 1
                    END,
                    created_at ASC
                LIMIT 1
            """).fetchone()

            if row is None:

                return self._claim_due(conn)

            status = {'queued': 'planning', 'design_queued': 'designing',
                      'approved': 'developing'}[row['status']]

            conn.execute("""
                UPDATE jobs
                SET status = ?, updated_at = ?
                WHERE id = ?
            """, (
                status,
                now(),
                row["id"],
            ))

            return self._get(conn, row['id'])

    def _claim_due(self, conn):
        """Same BEGIN IMMEDIATE and single-active-job guard as explicit work."""
        current = int(time.time())
        row = conn.execute("""
            SELECT j.id,j.status,j.project_id,j.result,j.updated_at,g.*
            FROM job_resume_grants g JOIN jobs j ON j.id=g.job_id
            WHERE j.status IN ('quota_waiting','rate_waiting') AND g.resume_at<=?
            ORDER BY g.resume_at,j.created_at,j.id LIMIT 1
        """, (current,)).fetchone()
        if not row:
            return None
        job_id = row['id']
        try:
            grants.check_due(conn, row, current)
            job = self._get(conn, job_id)
            if not row['thread_id'] or row['thread_id'] != job['result'].get('thread_id'):
                raise ValueError('原等待线程已改变')
            designs.verified_design(conn, job, resuming=True)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
            grants.revoke(conn, job_id)
            conn.execute("UPDATE jobs SET updated_at=? WHERE id=?", (now(), job_id))
            return None
        conn.execute("""UPDATE job_resume_grants SET attempts=attempts+1,
                        resume_at=NULL,wait_digest=NULL WHERE job_id=?""", (job_id,))
        conn.execute("""UPDATE jobs SET status='developing',updated_at=?,result=NULL,error=NULL
                        WHERE id=?""", (now(), job_id))
        # Only the claiming Worker receives this control; it is never a plan field.
        return dict(self._get(conn, job_id), auto_thread=row['thread_id'])

    def save_plan(self, job_id, plan, project_id=None, *, require_review=False):

        plan = tag_plan(plan)
        plan.pop(designs.SOURCE_KEY, None)

        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT requirement,status FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row and row['status'] == 'planning':
                from core.v4.acceptance_planning import validate_review
                validate_review(plan, row['requirement'], mandatory=require_review)
                digest = designs.source_digest(job_id, row['requirement'], plan)
                if 'acceptance_policy' in plan:
                    conn.execute('INSERT INTO acceptance_pins(job_id,policy,source_sha256) VALUES (?,?,?)',
                                 (job_id, plan['acceptance_policy'], digest))
                if 'design_review' not in plan:
                    plan[designs.SOURCE_KEY] = digest

            cursor = conn.execute("""
                UPDATE jobs
                SET plan = CASE WHEN status='cancel_requested' THEN NULL ELSE ? END,
                    project_id = ?,
                    status = CASE WHEN status='cancel_requested' THEN 'cancelled' ELSE 'awaiting_approval' END,
                    updated_at = ?
                WHERE id = ?
                AND status IN ('planning','cancel_requested')
            """, (
                json.dumps(plan, ensure_ascii=False),
                project_id,
                now(),
                job_id,
            ))

            if cursor.rowcount != 1:

                raise RuntimeError("项目状态不允许保存方案")

            designs.register(conn, job_id, plan)

    def approve(self, job_id):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                if not conn.execute("SELECT 1 FROM jobs WHERE id=? AND status='awaiting_approval'", (job_id,)).fetchone():
                    return False
                target = designs.next_status(conn, job_id, pin=True)
            except (TypeError, ValueError, RecursionError, OverflowError):
                return False
            if target == 'queued':
                return False
            return conn.execute("""
                UPDATE jobs SET status=?, updated_at=? WHERE id=? AND status='awaiting_approval'
            """, (target, now(), job_id)).rowcount == 1

    def start(self, job_id, updated_at, *, auto_resume=False):
        """One-use compare-and-set. Return the approved snapshot before a worker can claim it."""
        if type(auto_resume) is not bool:
            return None
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute("""
                SELECT * FROM jobs WHERE id=? AND status='awaiting_start' AND updated_at=?
            """, (job_id, updated_at)).fetchone()
            if not row:
                return None
            try:
                job = self.decode(row)
                designs.verified_design(conn, job, starting=True)
            except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
                return None
            grants.authorize(conn, job_id, auto_resume)
            stamp = now()
            conn.execute("UPDATE jobs SET status='approved',updated_at=? WHERE id=?", (stamp, job_id))
            return self._get(conn, job_id)

    def pause(self, job_id):
        # Only approved development can be resumed. Never promote an unapproved plan.
        with self.connect() as conn:
            return conn.execute("""
                UPDATE jobs SET status=CASE WHEN status IN ('approved','quota_waiting','rate_waiting')
                    THEN 'paused' ELSE 'pause_requested' END,
                    result=CASE WHEN status IN ('quota_waiting','rate_waiting') THEN NULL ELSE result END,
                    updated_at=? WHERE id=? AND (status IN ('quota_waiting','rate_waiting')
                    OR (plan IS NOT NULL AND status IN
                        ('approved','developing','verifying','building','testing','repairing')))
            """, (now(), job_id)).rowcount == 1

    def resume(self, job_id):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            waiting = conn.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','approved','awaiting_approval','design_queued','awaiting_design','awaiting_start')").fetchone()[0]
            if waiting >= MAX_QUEUED_JOBS:
                return False
            if not conn.execute("""
                SELECT 1 FROM jobs WHERE id=? AND status IN ('paused','stage_waiting','quota_waiting','rate_waiting')
            """, (job_id,)).fetchone():
                return False
            try:
                if designs.next_status(conn, job_id, pin=True) != 'awaiting_start':
                    return False
            except (TypeError, ValueError, RecursionError, OverflowError):
                return False
            return conn.execute("""
                UPDATE jobs SET status='awaiting_start', error=NULL, result=NULL, updated_at=?
                WHERE id=? AND status IN ('paused','stage_waiting','quota_waiting','rate_waiting') AND plan IS NOT NULL
            """, (now(), job_id)).rowcount == 1

    def cancel(self, job_id):
        with self.connect() as conn:
            return conn.execute("""
                UPDATE jobs SET status=CASE WHEN status IN ('queued','approved','awaiting_approval','design_queued',
                    'awaiting_design','awaiting_start','paused','stage_waiting','quota_waiting','rate_waiting')
                    THEN 'cancelled' ELSE 'cancel_requested' END,
                    result=CASE WHEN status IN ('stage_waiting','quota_waiting','rate_waiting')
                                THEN NULL ELSE result END, updated_at=?
                WHERE id=? AND status IN ('queued','approved','awaiting_approval','design_queued','awaiting_design','awaiting_start','paused','stage_waiting',
                    'quota_waiting','rate_waiting','planning','designing','developing','verifying','building','testing','repairing','pause_requested')
            """, (now(), job_id)).rowcount == 1

    def recover_interrupted(self):

        with self.connect() as conn:

            cursor = conn.execute("""
                UPDATE jobs
                SET status = CASE status WHEN 'pause_requested' THEN 'paused'
                      WHEN 'cancel_requested' THEN 'cancelled' ELSE 'interrupted' END,
                    updated_at = ?
                WHERE status IN (
                    'planning', 'designing',
                    'developing',
                    'building',
                    'testing',
                    'repairing',
                    'delivering', 'verifying', 'pause_requested', 'cancel_requested'
                )
            """, (now(),))

            return cursor.rowcount

    def finish(self, job_id, success, result=None, error=None):

        status = "completed" if success else "failed"
        if isinstance(result, dict) and result.get('status') in ('stage_waiting', *grants.WAITING):
            if success or result.get('success') is not False:
                raise ValueError("等待中的任务不能标记为交付成功")
            status, error = result['status'], None

        with self.connect() as conn:
            if status in grants.WAITING:
                conn.execute('BEGIN IMMEDIATE')
                job = self._get(conn, job_id)
                if not job:
                    raise RuntimeError("当前任务状态不允许结束")
                result, valid = _wait_result(status, result, job['plan'], job['project_id'])

            # Serialize the stage boundary with pause/cancel. Never turn a
            # planning, design or final delivery result into resumable work.
            cursor = conn.execute("""
                UPDATE jobs
                SET status = CASE status WHEN 'cancel_requested' THEN 'cancelled'
                      WHEN 'pause_requested' THEN 'paused' ELSE ? END,
                    result = CASE WHEN status IN ('cancel_requested','pause_requested') THEN NULL ELSE ? END,
                    error = CASE WHEN status IN ('cancel_requested','pause_requested') THEN NULL ELSE ? END,
                    updated_at = ?
                WHERE id = ?
                AND (? NOT IN ('stage_waiting','quota_waiting','rate_waiting')
                     OR status IN ('pause_requested','cancel_requested')
                     OR (plan IS NOT NULL AND status IN
                         ('developing','verifying','building','testing','repairing')))
                AND status IN (
                    'planning', 'designing',
                    'developing',
                    'building',
                    'testing',
                    'repairing',
                    'delivering', 'verifying', 'pause_requested', 'cancel_requested'
                )
            """, (
                status,
                json.dumps(
                    result,
                    ensure_ascii=False
                ) if result is not None else None,
                error,
                now(),
                job_id,
                status,
            ))

            if cursor.rowcount != 1:

                raise RuntimeError("当前任务状态不允许结束")

            if status in grants.WAITING:
                if valid:
                    grants.schedule(conn, job_id, result, int(time.time()))
                else:
                    grants.revoke(conn, job_id)

    def attach_project(self, job_id, project_id):

        if not re.fullmatch(
            r"[A-Za-z0-9_-]+",
            project_id,
        ):

            raise ValueError("非法项目编号")

        with self.connect() as conn:

            cursor = conn.execute("""
                UPDATE jobs
                SET project_id = ?,
                    updated_at = ?
                WHERE id = ?
                AND status IN ('developing','pause_requested','cancel_requested')
                AND (
                    project_id IS NULL
                    OR project_id = ?
                )
            """, (
                project_id,
                now(),
                job_id,
                project_id,
            ))

            if cursor.rowcount != 1:

                raise RuntimeError("项目关联失败")

    def retry(self, job_id):

        with self.connect() as conn:

            conn.execute("BEGIN IMMEDIATE")

            count = conn.execute("""
                SELECT COUNT(*) FROM jobs
                WHERE status IN (
                    'queued',
                    'awaiting_approval', 'design_queued', 'awaiting_design', 'awaiting_start',
                    'approved'
                )
            """).fetchone()[0]

            if count >= MAX_QUEUED_JOBS:

                return False

            row = conn.execute("""
                SELECT status, plan
                FROM jobs
                WHERE id = ?
            """, (job_id,)).fetchone()

            if row is None:

                return False

            if row["status"] not in (
                "failed",
                "interrupted",
            ):

                return False

            try:
                status = designs.next_status(conn, job_id, pin=True)
            except (TypeError, ValueError, RecursionError, OverflowError):
                return False

            cursor = conn.execute("""
                UPDATE jobs
                SET status = ?,
                    error = NULL,
                    result = NULL,
                    updated_at = ?
                WHERE id = ?
            """, (
                status,
                now(),
                job_id,
            ))

            return cursor.rowcount == 1

    def set_stage(self, job_id, stage=None):
        """The final delivering transition and stop requests serialize in one database."""
        stages = ('developing', 'verifying', 'building', 'testing', 'repairing', 'delivering')
        if stage is not None and stage not in stages:
            raise ValueError("非法执行阶段")
        with self.connect() as conn:
            if stage is not None:
                conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT status FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row is None:
                raise RuntimeError('执行任务已不存在')
            status = row['status']
            if status in ('pause_requested', 'cancel_requested'):
                return 'pause' if status == 'pause_requested' else 'cancel'
            if status not in stages or (status == 'delivering' and stage not in (None, 'delivering')):
                raise RuntimeError('执行阶段更新失败')
            if stage is not None and status != stage:
                conn.execute('UPDATE jobs SET status=?,updated_at=? WHERE id=?', (stage, now(), job_id))
            return None
