"""Portable source paths and inert dotenv templates, shared from planning to export."""
import os
import re
import stat
from pathlib import Path


IGNORED_NAMES = {
    ".git",
    ".v3.lock",
    ".v4-global.lock",
    ".studio-deps",
    ".go-cache",
    ".go-mod-cache",
    ".pytest_cache",
    "tasks.db-journal",
    ".env",
    ".venv",
    ".ssh",
    ".codex",
    ".openclaw",
    ".npmrc",
    ".pypirc",
    "__pycache__",
    "node_modules",
    "logs",
    "vendor",
    "dist",
    "build",
    "target",
    ".gradle",
    ".dart_tool",
    "tasks.db",
    "tasks.db-wal",
    "tasks.db-shm",
    "credentials.json",
    "auth.json",
}

IGNORED_SUFFIXES = {
    ".pem",
    ".key",
    ".pfx",
    ".p12",
    ".sqlite",
    ".sqlite3",
    ".db",
}

MAX_TEMPLATE_BYTES = 16 * 1024
_TEMPLATE = '.env.example'
_PRIVATE = {'.netrc', '_netrc', '.aws', '.gnupg', '.git-credentials', '.pgpass',
            'id_rsa', 'id_ed25519', 'id_ecdsa', 'id_dsa', 'control.key'}
_SIDECARS = ('.db-wal', '.db-shm', '.db-journal', '.sqlite-wal', '.sqlite-shm',
             '.sqlite3-wal', '.sqlite3-shm')


SCOPES = {
    "designer": "design/",
    "frontend_app": "frontend/app/",
    "frontend_web": "frontend/web/",
    "frontend_h5": "frontend/h5/",
    "frontend_admin": "frontend/admin/",
    "backend": "backend/",
    "tester": "tests/"
}


def is_env_template(name):
    return isinstance(name, str) and name.rsplit('/', 1)[-1] == _TEMPLATE


def safe_component(part, *, leaf):
    if part == _TEMPLATE:
        return leaf  # never a directory; bytes are checked separately at each boundary
    key = part.casefold()
    return (0 < len(part) <= 255 and len(part.encode('utf-8', 'surrogatepass')) <= 255
            and part.isprintable() and not part.endswith((' ', '.'))
            and not re.search(r'[\\/:<>"|?*]', part)
            and not re.fullmatch(r'(?i)(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?', part)
            and key not in IGNORED_NAMES and key not in _PRIVATE
            and not key.startswith(('.env.', '.repair-')) and not key.endswith(_SIDECARS)
            and Path(key).suffix not in IGNORED_SUFFIXES)


def safe_source_path(name):
    # Leave room for the release archive's source/ prefix and directory level.
    if not isinstance(name, str) or not 0 < len(name) <= 1024 - len('source/'):
        return False
    parts = name.split('/')
    return len(parts) <= 31 and all(safe_component(p, leaf=i == len(parts) - 1)
                                    for i, p in enumerate(parts))


def valid_env_template(raw):
    """Only ASCII variable declarations with empty values. No comments or interpolation."""
    if not isinstance(raw, (bytes, str)) or not 0 < len(raw) <= MAX_TEMPLATE_BYTES or not raw.isascii():
        return False
    text = raw.decode('ascii') if isinstance(raw, bytes) else raw
    seen = set()
    for line in text.replace('\r\n', '\n').split('\n'):
        if not line:
            continue
        if not re.fullmatch('[A-Za-z_][A-Za-z0-9_]{0,63}=', line) or line in seen:
            return False
        seen.add(line)
    return bool(seen)


class UnsafeTemplate(ValueError):
    def __init__(self):
        super().__init__('配置模板 .env.example 只允许 KEY= 空值声明，禁止真实值、注释或链接')


def read_env_template(path):
    """Return the checked bytes, never reopen a validated path to copy its contents."""
    if path.resolve() != path or not is_env_template(path.name):
        raise UnsafeTemplate()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_TEMPLATE_BYTES:
            raise UnsafeTemplate()
        data = stream.read(MAX_TEMPLATE_BYTES + 1)
    if not valid_env_template(data):
        raise UnsafeTemplate()
    return data
