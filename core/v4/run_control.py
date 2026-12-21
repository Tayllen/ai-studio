"""Cooperative control and read-only telemetry. No LangGraph dependency in the Dashboard."""
import hashlib
import json
import sqlite3
import time
import threading
import uuid
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path

from core.v3.generation import public_issue
from providers.failures import WAIT_REASONS, from_exception

WAITING = ('quota_waiting', 'rate_waiting')


class StopWorkflow(Exception):
    def __init__(self, action):
        self.action = action
        super().__init__(action)


_observer = ContextVar('studio_run', default=None)
_node = ContextVar('studio_node', default='repair')


@contextmanager
def observe(run, node='repair'):
    token = _observer.set(run)
    node_token = _node.set(node)
    try:
        yield
    finally:
        _observer.reset(token)
        _node.reset(node_token)


def current_thread_id():
    run = _observer.get()
    return run.thread if run is not None else None


def generation_event(state):
    run = _observer.get()
    if run:
        run.event('generation:' + _node.get(), state)


def model_start(provider, model, wait_ms):
    run = _observer.get()
    if run:
        boundary()
        name = model or 'default'
        label = name if name.startswith(provider + '/') else f'{provider}/{name}'
        run.event('model:' + _node.get(), label[:120], wait_ms=wait_ms)


def boundary(stage=None, node=None):
    """Call outside broad exception handlers; cancelled repairs must unwind their transaction."""
    run = _observer.get()
    if run:
        action = run.signal(stage)
        if action:
            raise StopWorkflow(action)
        if node:
            run.event(node, stage or 'progress')


def current_run():
    run = _observer.get()
    return run if isinstance(run, RunJournal) else None


def register_wait(error):
    # Called inside the limiter slot *before* it wakes a queued sibling.
    run = current_run()
    if run and error.code in WAIT_REASONS:
        node = _node.get()
        run.wait_for(error, node[5:] if node.startswith('task:') else None)


def invoke_development(router, role, prompt):
    """Only an approved development run can suspend. Other callers keep their own policy."""
    run = current_run()
    if not run:
        return router.invoke(role, prompt)
    for attempt in range(2):
        boundary()
        try:
            return router.invoke(role, prompt)
        except StopWorkflow:
            raise
        except Exception as exc:
            failure = from_exception(exc)
            if failure.code in WAIT_REASONS:
                register_wait(failure)
                raise StopWorkflow('pause') from None
            # A local deadline, invalid credentials, a code error or ambiguous failure
            # must not silently buy another long request. Only retry a transport error.
            if attempt or failure.code != 'provider_network':
                raise failure from None
            boundary()
            generation_event('network_retry')
            time.sleep(1)


def now_ms():
    return time.time_ns() // 1_000_000


def _position(db, thread, blockers, task_id, drafts):
    # Bind the automatic continuation to the exact frontier and provider routing.
    # The wait record holds only a digest, never raw transport events or code.
    rows = [tuple(r) for r in db.execute('SELECT id,status,attempts,error,result FROM tasks ORDER BY id')]
    checkpoint = db.execute("SELECT cid FROM lg_checkpoints WHERE thread=? AND ns='' ORDER BY cid DESC LIMIT 1",
                            (thread,)).fetchone()
    if not checkpoint:
        raise RuntimeError('缺少等待检查点，禁止自动继续')
    payload = json.dumps([thread, checkpoint[0], rows, blockers, task_id, drafts], separators=(',', ':')).encode()
    config = Path(__file__).resolve().parents[2] / 'config/models_v3.json'
    return hashlib.sha256(payload + config.read_bytes()).hexdigest()


class RunJournal:
    def __init__(self, store, plan, requirement, control, *, reviewed, new_release, accept_existing=False,
                 auto_thread=None):
        self.store = store
        self.control = control
        self.model_wait = None
        self.auto_blockers = []
        self.resume_task = None
        self.repair_steps = []
        self._saved_steps = False
        self._wait_lock = threading.Lock()
        owner = 'worker' if control else 'cli'
        identity = json.dumps([plan, requirement, reviewed, new_release, accept_existing], sort_keys=True, ensure_ascii=False)
        binding = hashlib.sha256(identity.encode()).hexdigest()
        with store.session() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS workflow_runs (
                    thread TEXT PRIMARY KEY, binding TEXT NOT NULL, owner TEXT NOT NULL,
                    status TEXT NOT NULL, stage TEXT NOT NULL, request TEXT,
                    started_ms INTEGER NOT NULL, updated_ms INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS workflow_events (
                    seq INTEGER PRIMARY KEY, thread TEXT NOT NULL, at_ms INTEGER NOT NULL,
                    node TEXT NOT NULL, state TEXT NOT NULL, elapsed_ms INTEGER, wait_ms INTEGER);
                CREATE INDEX IF NOT EXISTS workflow_event_index ON workflow_events(thread,seq);
            ''')
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM workflow_runs ORDER BY rowid DESC LIMIT 1').fetchone()
            self.reopening = bool(row and row['status'] in ('running', 'paused', 'interrupted', 'stage_waiting', *WAITING))
            if row and row['status'] in WAITING:
                saved = db.execute('SELECT * FROM workflow_waits WHERE thread=?', (row['thread'],)).fetchone()
                if not saved:
                    raise RuntimeError('缺少原等待记录，拒绝恢复')
                self.resume_task = saved['task_id']
                drafts = db.execute('SELECT steps FROM workflow_repair_drafts WHERE thread=?',
                                    (row['thread'],)).fetchone()
                raw = drafts['steps'] if drafts else None
                if saved['position'] != _position(db, row['thread'], saved['blockers'], self.resume_task, raw):
                    raise RuntimeError('任务位置或模型路由已改变，拒绝恢复')
                self.repair_steps = json.loads(raw) if raw else []
                self._saved_steps = bool(raw)
            if auto_thread is not None:
                if (not control or not row or row['thread'] != auto_thread or row['status'] not in WAITING
                        or row['request'] is not None):
                    raise RuntimeError('自动继续与原等待线程不符')
                self.auto_blockers = json.loads(saved['blockers'])
            if self.reopening:
                if row['binding'] != binding or row['owner'] != owner:
                    raise RuntimeError('未结束的检查点与方案、需求、复核参数或执行入口不一致，拒绝恢复')
                self.thread = row['thread']
                db.execute('''UPDATE workflow_runs SET status='running', stage='developing',
                    request=CASE WHEN status='paused' THEN NULL ELSE request END, updated_ms=? WHERE thread=?''',
                           (now_ms(), self.thread))
            else:
                self.thread = uuid.uuid4().hex
                db.execute('''INSERT INTO workflow_runs VALUES (?,?,?,'running','developing',NULL,?,?)''',
                           (self.thread, binding, owner, now_ms(), now_ms()))
        self.event('workflow', 'resuming' if self.reopening else 'started')

    def event(self, node, state, elapsed_ms=None, wait_ms=None):
        with self.store.session() as db:
            db.execute('''INSERT INTO workflow_events(thread,at_ms,node,state,elapsed_ms,wait_ms)
                          VALUES (?,?,?,?,?,?)''', (self.thread, now_ms(), node, state, elapsed_ms, wait_ms))

    def wait_for(self, error, task_id):
        reason = WAIT_REASONS[error.code]
        # Round up relative delays: never announce an earlier eligible instant.
        due = (now_ms() + 999) // 1000 + error.retry_after if error.retry_after else None
        with self._wait_lock:
            prior = self.model_wait
            if prior:
                due = max(prior['retry_at'] or 0, due or 0) or None
                if prior['reason'] == 'quota' or reason == 'rate':
                    self.model_wait = dict(prior, retry_at=due)
                    return
            self.model_wait = dict(reason=reason, provider=error.provider, task_id=task_id, retry_at=due)

    def signal(self, stage=None):
        return self.user_request(stage) or ('pause' if self.model_wait else None)

    def user_request(self, stage=None):
        if self.control:
            request = self.control(stage)
            if request or not stage:
                return request
        with self.store.session() as db:
            if stage:
                db.execute('''UPDATE workflow_runs SET stage=?,updated_ms=?
                              WHERE thread=? AND request IS NULL''', (stage, now_ms(), self.thread))
            request = db.execute('SELECT request FROM workflow_runs WHERE thread=?', (self.thread,)).fetchone()[0]
        if stage and not request:
            self.event('workflow', stage)
        return request

    def finish(self, status, *, blockers=()):
        with self.store.session() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT request FROM workflow_runs WHERE thread=?', (self.thread,)).fetchone()
            if row['request'] == 'cancel':
                status = 'cancelled'
            elif status in WAITING and row['request'] == 'pause':
                status = 'paused'
            if status in WAITING:
                db.execute("""CREATE TABLE IF NOT EXISTS workflow_waits (
                    thread TEXT PRIMARY KEY, position TEXT NOT NULL, blockers TEXT NOT NULL,
                    provider TEXT NOT NULL, task_id TEXT, retry_at INTEGER)""")
                # Validated *source changes* only, separate from checkpoints, never shipped.
                db.execute('''CREATE TABLE IF NOT EXISTS workflow_repair_drafts (
                    thread TEXT PRIMARY KEY, steps TEXT NOT NULL)''')
                drafts = json.dumps(self.repair_steps, ensure_ascii=False) if self.repair_steps else None
                if drafts:
                    db.execute('INSERT OR REPLACE INTO workflow_repair_drafts VALUES (?,?)', (self.thread, drafts))
                held = json.dumps(sorted(blockers))
                waiting = self.model_wait
                db.execute('INSERT OR REPLACE INTO workflow_waits VALUES (?,?,?,?,?,?)',
                           (self.thread, _position(db, self.thread, held, waiting['task_id'], drafts),
                            held, waiting['provider'], waiting['task_id'], waiting['retry_at']))
            elif self._saved_steps:
                db.execute('DELETE FROM workflow_repair_drafts WHERE thread=?', (self.thread,))
            db.execute('''UPDATE workflow_runs SET status=?,request=NULL,updated_ms=? WHERE thread=?''',
                       (status, now_ms(), self.thread))
        self.event('workflow', status)
        return status


def _database(root):
    path = Path(root) / 'tasks.db'
    if not path.is_file() or path.is_symlink() or path.resolve() != path:
        return None
    return path


def request_cli(root, action):
    """The CLI owner can request a stop without waiting on the project's execution lock."""
    path = _database(root)
    if not path or action not in ('pause', 'cancel'):
        return False
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=5)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='workflow_runs'").fetchone():
            return False
        changed = db.execute('''UPDATE workflow_runs SET request=?, updated_ms=?
            WHERE rowid=(SELECT max(rowid) FROM workflow_runs) AND owner='cli' AND status='running'
            AND stage!='delivering' AND (request IS NULL OR (request='pause' AND ?='cancel'))''',
                             (action, now_ms(), action)).rowcount
        if not changed and action == 'cancel':
            changed = db.execute('''UPDATE workflow_runs SET status='cancelled', updated_ms=?
                WHERE rowid=(SELECT max(rowid) FROM workflow_runs) AND owner='cli' AND status IN ('paused', 'stage_waiting', 'quota_waiting', 'rate_waiting') ''',
                                 (now_ms(),)).rowcount
        return changed == 1


def snapshot(root):
    """Read a coherent bounded view. Never return checkpoints, raw errors or prompt content."""
    path = _database(root)
    if not path:
        return None
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'workflow_runs', 'workflow_events', 'tasks', 'lg_checkpoints'} <= tables:
            return None
        row = db.execute('''SELECT thread,owner,status,stage,request,started_ms,updated_ms
                            FROM workflow_runs ORDER BY rowid DESC LIMIT 1''').fetchone()
        if not row:
            return None
        thread = row['thread']
        nodes = [dict(t) for t in db.execute('SELECT id,role,status,attempts,substr(error,1,512) AS raw_error FROM tasks ORDER BY rowid LIMIT 100')]
        timings = {t['node']: dict(t) for t in db.execute('''SELECT e.node,e.at_ms,e.state,e.elapsed_ms,e.wait_ms
            FROM workflow_events e JOIN (SELECT max(seq) AS last FROM workflow_events WHERE thread=?
            AND node LIKE 'task:%' GROUP BY node) n ON n.last=e.seq''', (thread,))}
        for t in nodes:
            raw = t.pop('raw_error')
            if t['status'] in ('failed', 'blocked'):
                t['issue'] = public_issue(raw)
            sample = timings.get('task:' + t['id'])
            if sample:
                t['elapsed_ms'] = (max(0, now_ms() - sample['at_ms']) if sample['state'] == 'running'
                                   and t['status'] == 'running' else sample['elapsed_ms'])
                t['wait_ms'] = sample['wait_ms']
        events = [dict(e) for e in db.execute('''SELECT seq,at_ms,node,state,elapsed_ms,wait_ms
            FROM workflow_events WHERE thread=? ORDER BY seq DESC LIMIT 60''', (thread,))]
        checkpoints = [dict(c) for c in db.execute('''SELECT cid,step,at_ms FROM lg_checkpoints
            WHERE thread=? AND ns='' ORDER BY cid DESC LIMIT 20''', (thread,))]
        extra = {}
        if row['status'] in WAITING and 'workflow_waits' in tables:
            wait = db.execute('SELECT provider, task_id, retry_at FROM workflow_waits WHERE thread=?', (thread,)).fetchone()
            if (wait and wait['provider'] in ('unknown', 'openrouter', 'codex')
                    and (wait['task_id'] is None or any(n['id'] == wait['task_id'] for n in nodes))
                    and (wait['retry_at'] is None or type(wait['retry_at']) is int)):
                extra['wait'] = dict(wait, reason=row['status'].removesuffix('_waiting'))
        return {**dict(row), **extra, 'nodes': nodes, 'events': events, 'checkpoints': checkpoints,
                'completed': sum(n['status'] == 'completed' for n in nodes), 'total': len(nodes)}
