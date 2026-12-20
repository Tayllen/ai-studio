"""Container-only driver. Its source is passed to isolated Python, never imported from the project."""
import hashlib
import http.client
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


CHANNELS = ('payment', 'refund', 'sms', 'map', 'wechat', 'message', 'printer', 'medical')
MODES = ('success', 'failure', 'timeout', 'replay')
LIMIT = 65536


def simulator(modes):
    # Synthetic acknowledgements only. No forwarding, credentials, business payloads or PII logs.
    seen, counts, lock = {}, {}, threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            channel = self.path[1:]
            if channel not in modes or channel not in CHANNELS:
                return self.send_error(404)
            size = self.headers.get('Content-Length', '')
            if not size.isdecimal() or int(size) > 8192:
                return self.send_error(413)
            key = self.headers.get('Idempotency-Key', '')
            if not re.fullmatch('[A-Za-z0-9_-]{1,64}', key):
                return self.send_error(400)
            payload = hashlib.sha256(self.rfile.read(int(size))).hexdigest()
            ref = hashlib.sha256((channel + ':' + key).encode()).hexdigest()[:20]
            mode = modes[channel]
            with lock:
                token = (channel, key)
                duplicate = token in seen
                conflict = seen.setdefault(token, payload) != payload
                counts[channel] = counts.get(channel, 0) + 1
            code = 409 if conflict else {'success': 200, 'failure': 422, 'timeout': 504, 'replay': 200}[mode]
            if mode == 'timeout':
                time.sleep(0.5)
            body = json.dumps({'simulation': True, 'ok': code == 200, 'reference': 'SIM-' + ref,
                               'duplicate': duplicate, 'mode': mode,
                               'events': [ref] * (2 if mode == 'replay' else 1) if code == 200 else []}).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, counts


def request(key, body=None):
    method, path = key.split(' ', 1)
    if method not in ('GET', 'POST') or not re.fullmatch(r'/[A-Za-z0-9_/?=&.%-]{0,240}', path):
        raise ValueError('invalid request')
    conn = http.client.HTTPConnection('127.0.0.1', 8000, timeout=4)
    try:
        conn.request(method, path, None if body is None else json.dumps(body), {'Content-Type': 'application/json'})
        result = conn.getresponse()
        raw = result.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError('oversized response')
        return {'status': result.status, 'body': json.loads(raw) if raw else None}
    finally:
        conn.close()


def database(path, tables):
    if path.is_symlink() or not path.is_file():
        raise ValueError('missing database')
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=4)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA quick_check').fetchone() != ('ok',) or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('database inconsistent')
        if not all(re.fullmatch('[a-zA-Z_]\\w{0,63}', t) for t in tables):
            raise ValueError('invalid table name')
        physical = {name for name, kind in db.execute('SELECT name, type FROM pragma_table_list') if kind == 'table'}
        if not set(tables) <= physical:
            raise ValueError('expected a real SQLite table')
        return {name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in tables}
    finally:
        db.close()


def run():
    if Path.cwd() != Path('/workspace') or os.environ.get('STUDIO_ISOLATED_JOURNEY') != '1':
        raise RuntimeError('isolated run required')
    db = Path('/workspace/.studio-deps/acceptance.sqlite3')
    if db.exists() or db.is_symlink():
        raise ValueError('new database required')
    link = socket.socket(socket.AF_UNIX)
    link.connect('/workspace/.studio-journey.sock')
    link.settimeout(150)
    reader = link.makefile('rb')

    def read():
        raw = reader.readline(LIMIT + 1)
        if not raw or len(raw) > LIMIT:
            raise ValueError('invalid frame')
        return json.loads(raw)

    def send(data):
        link.sendall(json.dumps(data, allow_nan=False, separators=(',', ':')).encode() + b'\n')

    config = read()
    server, counts = simulator(config['simulate'])
    env = dict(os.environ,
               STUDIO_SIMULATOR_URL='http://127.0.0.1:' + str(server.server_port),
               STUDIO_ENV='test', HOST='127.0.0.1', PORT='8000', PYTHONDONTWRITEBYTECODE='1')
    if config['tables']:
        env.update(STUDIO_SQLITE=str(db), DATABASE_URL='sqlite:///' + str(db))
    else:
        env.pop('STUDIO_SQLITE', None)
        env.pop('DATABASE_URL', None)
    kwargs = dict(env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    proc = None

    def stop():
        if proc is None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=2)
        except ProcessLookupError:
            proc.wait(timeout=2)

    def start():
        nonlocal proc
        command = [sys.executable, '-s', '-m']
        if config['driver'] == 'asgi':
            command += ['uvicorn', config['entry'], '--host', '127.0.0.1', '--port', '8000', '--no-access-log']
        else:
            command.append(config['entry'])
        proc = subprocess.Popen(command, **kwargs)
        for _ in range(100):
            if proc.poll() is not None:
                break
            try:
                if request('GET ' + config['health'])['status'] == 200:
                    return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(.1)
        raise RuntimeError('health check failed')

    try:
        for module in config['bootstrap']:
            subprocess.run([sys.executable, '-s', '-m', module], timeout=30, check=True, **kwargs)
        start()
        send({'ready': True})
        while True:
            job = read()
            if job.get('finish'):
                stop()
                proc = None
                if not config['tables'] and (db.exists() or db.is_symlink()):
                    raise ValueError('unexpected SQLite usage')
                send({'tables': database(db, config['tables']) if config['tables'] else {}, 'simulated': counts})
                break
            if job.get('restart'):
                stop()
                start()
                send({'ready': True})
            else:
                send(request(job['key'], job.get('body')))
    finally:
        stop()
        server.shutdown()
        server.server_close()
        link.close()


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        print('isolated journey stopped:', type(exc).__name__, file=sys.stderr)
        sys.exit(1)
