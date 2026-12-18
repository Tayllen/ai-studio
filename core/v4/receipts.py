"""Local, operator-provisioned Ed25519 trust store. Projects cannot select a key or a command."""
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from core.v4.config import BASE_DIR

STORE = BASE_DIR / 'workspace/.assurance'
ROLES = frozenset({'android', 'ios', 'mini_program', 'wechat_android', 'wechat_ios',
                   'device_android', 'device_ios', 'review', 'business'})
READY = hashlib.sha256(b'studio:station:readiness:1').hexdigest()
HEX = re.compile('[a-f0-9]{64}')
IDENT = re.compile('[a-zA-Z0-9_-]{1,128}')
NAME = re.compile('[a-zA-Z0-9_-]{1,72}\\.[a-z0-9]{1,10}')
ED25519 = bytes.fromhex('302a300506032b6570032100')


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def binding(project, source, role, topic):
    if not (IDENT.fullmatch(project) and HEX.fullmatch(source) and role in ROLES
            and isinstance(topic, str) and 0 < len(topic) <= 1100 and topic.isprintable()):
        raise ValueError('invalid receipt binding')
    return dict(version=1, project=project, source=source, role=role, topic=topic)


def slot(bind):
    return sha(canonical(bind))


def _private(path):
    if path.resolve() != path:
        raise ValueError('linked evidence')
    for parent in [path, *path.parents]:
        info = parent.stat()
        if info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
            raise ValueError('unprotected evidence')
        if parent == STORE:
            return
    raise ValueError('outside trust store')


def read(path, maximum, *, digest_only=False):
    _private(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as file:
        st = os.fstat(file.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not 0 < st.st_size <= maximum:
            raise ValueError('invalid evidence file')
        if digest_only:
            return hashlib.file_digest(file, 'sha256').hexdigest()
        data = file.read(maximum + 1)
        if len(data) != st.st_size:
            raise ValueError('evidence changed')
        return data


def _verify(key, raw, signature):
    if len(key) != 44 or not key.startswith(ED25519) or len(signature) != 64:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        for name, data in [('key.der',key),('body',raw),('signature',signature)]:
            (Path(tmp) / name).write_bytes(data)
        result = subprocess.run(['/usr/bin/openssl', 'pkeyutl', '-verify', '-pubin', '-keyform', 'DER',
                                 '-inkey', 'key.der', '-rawin', '-in', 'body', '-sigfile', 'signature'],
                                cwd=tmp, env={'PATH':'/usr/bin:/bin'}, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return result.returncode == 0


def receipt(project, source, role, topic):
    """A missing, expired, cross-project or tampered proof is never execution evidence."""
    try:
        bind = binding(project, source, role, topic)
        folder = STORE / 'receipts' / slot(bind)
        raw = read(folder / 'receipt.json', 256 * 1024)
        key = read(STORE / 'keys' / (role + '.der'), 44)
        if not _verify(key, raw, read(folder / 'receipt.sig', 64)):
            return None
        data = json.loads(raw)
        if raw != canonical(data) or canonical(data['binding']) != canonical(bind) or data['status'] != 'passed':
            return None
        now = int(time.time())
        readiness = source == READY
        if type(data['issued']) is not int or not 0 <= now - data['issued'] <= (86400 if readiness else 30 * 86400):
            return None
        files = data['files']
        if not isinstance(data['facts'], dict) or not isinstance(files, dict) or not 1 <= len(files) <= 32:
            return None
        total = 0
        for name, digest in files.items():
            if not NAME.fullmatch(name) or name.startswith('receipt.') or not HEX.fullmatch(digest):
                return None
            path = folder / name
            total += path.stat().st_size
            if total > 2 * 1024**3 or read(path, 2 * 1024**3, digest_only=True) != digest:
                return None
        return {'signer':sha(key), 'proof':sha(raw), 'facts':data['facts'], 'files':files,
                'binding':bind, 'issued':data['issued']}
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError, subprocess.SubprocessError):
        return None


def ready(role):
    proof = receipt('station', READY, role, 'readiness')
    if proof and proof['facts'].get('checked') is True and 'probe.log' in proof['files']:
        version = proof['facts'].get('toolchain')
        return isinstance(version, str) and 0 < len(version.strip()) <= 200
    return False
