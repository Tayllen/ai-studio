import hashlib
import json
import os
import shutil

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

MAX_FILE_BYTES = 100 * 1024 ** 2

MAX_PROJECT_BYTES = 1024 ** 3

MAX_FILES = 20000


class WorkspaceManager:

    def ignored(self, path):

        return (
            path.name in IGNORED_NAMES
            or path.name.startswith((".env.", ".repair-"))
            or path.suffix.lower()
            in IGNORED_SUFFIXES
        )

    def files(self, source):
        source = Path(source).resolve()
        if not source.is_dir():
            raise ValueError("源项目不存在")
        total = count = 0

        def fail(error):
            raise error

        for current, dirs, files in os.walk(source, onerror=fail, followlinks=False):
            current = Path(current)
            dirs[:] = [name for name in dirs if not self.ignored(current / name)
                       and not (current / name).is_symlink()]
            for name in files:
                path = current / name
                if self.ignored(path) or path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
                count += 1
                total += size
                if size > MAX_FILE_BYTES or count > MAX_FILES or total > MAX_PROJECT_BYTES:
                    raise RuntimeError(f"文件大小、数量或项目容量超限: {path.name}")
                yield path, path.relative_to(source), size

    def hashes(self, source):
        result = {}
        for path, relative, _ in self.files(source):
            with path.open("rb") as handle:
                result[relative.as_posix()] = hashlib.file_digest(handle, "sha256").hexdigest()
        return result

    @staticmethod
    def fingerprint(hashes):
        return hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def copy_project(self, source, destination):
        source = Path(source).resolve()
        destination = Path(destination).resolve()
        if destination.is_relative_to(source) or source.is_relative_to(destination):
            raise ValueError("源目录与目标目录重叠")
        destination.mkdir(parents=True, exist_ok=True)
        total = count = 0
        for path, relative, size in self.files(source):
            target = destination / relative
            if target.resolve() != target or target.is_symlink():
                raise PermissionError("工作区包含链接")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            total += size
            count += 1
        return {"files": count, "bytes": total, "destination": str(destination)}
