"""Transient Worker → Dashboard metadata for one planning attempt, never model text.

The queue serializes jobs. Match both the job ID and its claim timestamp so a
stale file after a crash cannot attach to a retry. The child poll services the
heartbeat even when Codex emits no item events for a long time.
"""
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from core.v4.system_config import LIMITS


NO_EVENT_WARNING = 90
MAX_AGE = 8
MODEL = re.compile(r'(?:default|(?:gpt-|codex-|o[0-9])[a-zA-Z0-9._-]{0,72})')
PHASES = ('starting', 'started', 'activity', 'finishing')


def _path(db_path):
    return db_path.with_name(db_path.name + '.planning.json')


class PlanningActivity:
    def __init__(self, db_path, job, timeout):
        self.db_path = Path(db_path)
        self.job_id = job['id']
        self.claim = job['updated_at']
        self.timeout = timeout
        self.events = 0
        self.last_event = None
        self.phase = 'starting'
        self.next_check = self.next_publish = 0

    @contextmanager
    def observe(self, model):
        self.model = model if isinstance(model, str) and MODEL.fullmatch(model) else 'default'
        self.events, self.last_event, self.phase, self.next_check = 0, None, 'starting', 0
        self.start = time.monotonic()
        self._publish(self.start)
        try:
            yield
        finally:
            try:
                _path(self.db_path).unlink(missing_ok=True)
            except OSError:
                pass  # A failed cleanup expires and is ignored outside this claim.

    def _publish(self, now):
        self.next_publish = now + 2
        state = dict(id=self.job_id, claim=self.claim, model=self.model, phase=self.phase,
                     started=self.start, sample=now, last=self.last_event,
                     timeout=self.timeout, events=self.events)
        try:
            dst = _path(self.db_path)
            fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix='.planning-')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as out:
                    json.dump(state, out, allow_nan=False)
                os.replace(tmp, dst)
            finally:
                Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass  # Optional telemetry must never fail a paid request.

    def on_event(self, kind):
        if kind not in ('started', 'activity', 'finishing'):
            return
        now = time.monotonic()
        changed = self.phase != kind
        self.phase = kind
        self.last_event = now
        self.events += 1
        if changed or now >= self.next_publish:
            self._publish(now)

    def cancelled(self):
        now = time.monotonic()
        if now >= self.next_publish:
            self._publish(now)
        if now < self.next_check:
            return False
        self.next_check = now + 0.5
        return self.cancel_requested()

    def cancel_requested(self):
        # Unthrottled boundary check between two manager calls. No telemetry outside observe().
        # No parsing the plan or waiting for the normal 15s JobStore busy timeout.
        try:
            with closing(sqlite3.connect(self.db_path.resolve().as_uri() + '?mode=ro',
                                         uri=True, timeout=0.05)) as db:
                row = db.execute('SELECT status FROM jobs WHERE id=?', (self.job_id,)).fetchone()
            return row == ('cancel_requested',)
        except (OSError, sqlite3.Error):
            return False  # Transient contention: try again; save_plan also checks cancellation.


def read_activity(db_path, row):
    """Return only bounded counters for the matching attempt, or no telemetry."""
    if row['status'] != 'planning':
        return None
    try:
        fd = os.open(_path(Path(db_path)), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as src:
            st = os.fstat(src.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1
                    or st.st_mode & 0o077 or st.st_size > 2048):
                return None
            data = json.loads(src.read(2049))
        if data['id'] != row['id'] or data['claim'] != row['updated_at']:
            return None
        phase, model, count = data['phase'], data['model'], data['events']
        limit = data['timeout']
        lo, hi = LIMITS['CODEX_PLANNING_TIMEOUT']
        if (phase not in PHASES or not MODEL.fullmatch(model)
                or type(limit) is not int or not lo <= limit <= hi
                or type(count) is not int or not 0 <= count <= 1_000_000):
            return None
        now = time.monotonic()
        start, sample, last = data['started'], data['sample'], data['last']
        if not (type(start) in (float, int) and type(sample) in (float, int)
                and 0 <= start <= sample <= now and now - sample < MAX_AGE
                and now - start <= limit + MAX_AGE):
            return None
        if last is not None and not (type(last) in (float, int) and start <= last <= sample):
            return None
        if (last is None) != (count == 0) or (count == 0) != (phase == 'starting'):
            return None
        age = None if last is None else int(now - last)
        elapsed = int(now - start)
        if (elapsed if age is None else age) >= NO_EVENT_WARNING:
            phase = 'waiting'
        return dict(provider='codex', model=model, phase=phase, elapsed_s=elapsed,
                    timeout_s=limit, events=count, last_event_age_s=age)
    except (OSError, KeyError, ValueError, TypeError, OverflowError, RecursionError):
        return None
