import os
import shutil

from pathlib import Path


IGNORED_NAMES = {
    ".git",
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
            or path.name.startswith(".env.")
            or path.suffix.lower()
            in IGNORED_SUFFIXES
        )

    def copy_project(self, source, destination):

        source = Path(source).resolve()

        destination = Path(
            destination
        ).resolve()

        if not source.is_dir():
            raise ValueError("源项目不存在")

        if (
            destination.is_relative_to(source)
            or source.is_relative_to(destination)
        ):
            raise ValueError("源目录与目标目录重叠")

        destination.mkdir(
            parents=True,
            exist_ok=True,
        )

        total_bytes = 0

        total_files = 0

        for current, dirs, files in os.walk(
            source,
            followlinks=False,
        ):

            current = Path(current)

            dirs[:] = [
                name
                for name in dirs
                if not self.ignored(current / name)
                and not (current / name).is_symlink()
            ]

            relative = current.relative_to(source)

            target = destination / relative

            target.mkdir(
                parents=True,
                exist_ok=True,
            )

            for name in files:

                path = current / name

                if self.ignored(path):
                    continue

                if path.is_symlink():
                    continue

                if not path.is_file():
                    continue

                size = path.stat().st_size

                if size > MAX_FILE_BYTES:
                    raise RuntimeError(
                        f"文件过大: {path.name}"
                    )

                total_files += 1
                total_bytes += size

                if total_files > MAX_FILES:
                    raise RuntimeError("项目文件数量超限")

                if total_bytes > MAX_PROJECT_BYTES:
                    raise RuntimeError("项目复制容量超限")

                shutil.copy2(
                    path,
                    target / name,
                )

        return {
            "files": total_files,
            "bytes": total_bytes,
            "destination": str(destination),
        }
