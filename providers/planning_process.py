"""Linux-only, deadline-bound planning CLI transport; never log CLI data."""
import json
import math
import os
import selectors
import signal
import subprocess
import time
from contextlib import suppress


_OUTPUT_LIMIT = 8 * 1024 * 1024
_STDERR_TAIL = 8192
_CHUNK = 65536
_POLL = 0.1
_ITEMS = frozenset({
    'agentmessage', 'reasoning', 'plan', 'commandexecution', 'filechange',
    'mcptoolcall', 'dynamictoolcall', 'collabtoolcall', 'websearch',
    'todolist', 'imagegeneration', 'imageview', 'functioncall', 'websearchcall',
})


class PlanningCancelled(Exception):
    """The caller requested cancellation, not a provider failure."""


class PlanningOutputLimit(subprocess.SubprocessError):
    """The combined output budget was exceeded."""


def _kind(line):
    # Ignore ordinary logs and pathological container counts before allocating
    # a JSON object tree. This only affects telemetry, never returned stdout.
    if not line.lstrip().startswith(b'{') or line.count(b',') > 65536:
        return None
    try:
        event = json.loads(line.decode('utf-8'))
    except (ValueError, RecursionError):
        return None
    if not isinstance(event, dict):
        return None
    kind = event.get('type')
    if kind in ('thread.started', 'turn.started'):
        return 'started'
    if kind == 'turn.completed':
        return 'finishing'
    if kind in ('response.output_text.delta', 'response.reasoning_summary_text.delta',
                'response.reasoning_text.delta', 'response.function_call_arguments.delta'):
        if isinstance(event.get('delta'), str) and event['delta']:
            return 'activity'
    if kind in ('item.started', 'item.updated', 'item.completed',
                'response.output_item.added', 'response.output_item.done'):
        item = event.get('item')
        if not isinstance(item, dict) or item.get('role') not in (None, 'assistant'):
            return None
        name = item.get('type')
        if isinstance(name, str) and (name.replace('_', '').lower() in _ITEMS or
                                      (name == 'message' and item.get('role') == 'assistant')):
            return 'activity'
    return None


def _kill_group(pid):
    # Never poll()/wait() before signalling: the unreaped leader pins the PGID.
    with suppress(ProcessLookupError):
        os.killpg(pid, signal.SIGKILL)


def run_planning(command, *, prompt, cwd, env, timeout, on_event, cancelled) -> subprocess.CompletedProcess[str]:
    """Run one command. Callbacks are synchronous and should return promptly."""
    if not math.isfinite(timeout):
        raise ValueError('Invalid planning timeout')
    deadline = time.monotonic() + timeout
    next_check = 0.0

    def check(*, final=False):
        nonlocal next_check
        now = time.monotonic()
        if now >= deadline:
            raise subprocess.TimeoutExpired('planning', timeout)
        if final or now >= next_check:
            if cancelled():
                raise PlanningCancelled()
            now = time.monotonic()
            next_check = now + _POLL
            if now >= deadline:
                raise subprocess.TimeoutExpired('planning', timeout)
        return min(deadline, next_check) - now

    check()
    pending = memoryview(prompt.encode('utf-8'))
    check()
    stdout, stderr = bytearray(), bytearray()
    total = line_start = 0
    exited = False
    proc = subprocess.Popen(command, cwd=cwd, env=env, shell=False, start_new_session=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            bufsize=0)
    try:
        with selectors.DefaultSelector() as selector:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                os.set_blocking(stream.fileno(), False)
                mode = selectors.EVENT_WRITE if stream is proc.stdin else selectors.EVENT_READ
                selector.register(stream, mode)

            while True:
                check()
                # A helper may have inherited the pipes. Don't wait for its EOF
                # before detecting leader exit; drain buffered output after kill.
                if not exited and os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    _kill_group(proc.pid)
                    exited = True
                if not selector.get_map():
                    if exited:
                        break
                    # Pipe EOF can precede waitability by a few microseconds.
                    time.sleep(min(check(), 0.005))
                    continue
                for key, _ in selector.select(check()):
                    stream = key.fileobj
                    try:
                        if stream is proc.stdin:
                            if pending:
                                pending = pending[os.write(key.fd, pending[:_CHUNK]):]
                            if not pending:
                                selector.unregister(stream)
                                stream.close()
                            continue
                        chunk = os.read(key.fd, _CHUNK)
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        selector.unregister(stream)
                        stream.close()
                        continue
                    if not chunk:
                        selector.unregister(stream)
                        stream.close()
                    total += len(chunk)
                    if total > _OUTPUT_LIMIT:
                        raise PlanningOutputLimit()
                    if stream is proc.stderr:
                        stderr.extend(chunk)
                        del stderr[:-_STDERR_TAIL]
                        continue

                    # Only search new bytes; a long JSONL record can span many
                    # reads, including splits inside UTF-8 code points.
                    scan = len(stdout)
                    stdout.extend(chunk)
                    while line_start < len(stdout):
                        end = stdout.find(b'\n', scan)
                        if end < 0:
                            if chunk:
                                break
                            end = len(stdout)  # final record without newline
                        kind = _kind(stdout[line_start:end])
                        line_start = scan = end + 1
                        if kind:
                            check()
                            on_event(kind)
                        check()
        out = stdout.decode('utf-8', errors='replace')
        err = stderr.decode('utf-8', errors='replace')
        check(final=True)
    finally:
        try:
            if not exited:
                _kill_group(proc.pid)
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()
            proc.wait()
    return subprocess.CompletedProcess(command, proc.returncode, out, err)
