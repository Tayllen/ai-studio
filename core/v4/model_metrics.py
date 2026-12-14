"""Local Worker -> Dashboard telemetry. No provider imports, prompts, keys or task data."""
import json
import os
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / 'dashboard/runtime/model-concurrency.json'
FIELDS = ('limit', 'effective', 'active', 'queued', 'oldest_wait_ms', 'last_wait_ms',
          'cooldown_ms', 'rate_events', 'completed', 'failed', 'peak')
CHANNELS = ('global', 'codex', 'openrouter')


def _publish(path, channels):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.concurrency-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump({'at': time.monotonic_ns(), 'channels': channels}, out)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def read_metrics(path=PATH):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as src:
            info = os.fstat(src.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 8192:
                raise ValueError
            data = json.loads(src.read(8193))
        if type(data['at']) is not int or not 0 <= time.monotonic_ns() - data['at'] < 8_000_000_000:
            raise ValueError
        channels = {k: {field: data['channels'][k][field] for field in FIELDS} for k in CHANNELS}
        if any(type(n) is not int or n < 0 for row in channels.values() for n in row.values()):
            raise ValueError
        return {'available': True, 'channels': channels}
    except (OSError, TypeError, ValueError, KeyError, RecursionError):
        return {'available': False}


@contextmanager
def report_metrics(pool, path=PATH, interval=1):
    """Run under the exclusive Worker lock. Reporting failures never affect generation."""
    stop = threading.Event()

    def update():
        last, heartbeat = None, 0
        while not stop.is_set():
            state = pool.snapshot()
            if last != state or time.monotonic() >= heartbeat:
                try:
                    _publish(path, state)
                    last, heartbeat = state, time.monotonic() + 4
                except OSError:
                    pass
            stop.wait(interval)

    thread = threading.Thread(target=update, name='model-metrics', daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=2)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
