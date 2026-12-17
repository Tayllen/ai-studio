import hashlib
import json
import os
import shutil

from pathlib import Path

from core.v4.file_policy import is_env_template, read_env_template, safe_component, safe_source_path


MAX_FILE_BYTES = 100 * 1024 ** 2

MAX_PROJECT_BYTES = 1024 ** 3

MAX_FILES = 20000


class WorkspaceManager:

    def ignored(self, path, *, directory=False):
        return not safe_component(path.name, leaf=not directory)

    def files(self, source):
        source = Path(source).resolve()
        if not source.is_dir():
            raise ValueError("源项目不存在")
        total = count = 0

        def fail(error):
            raise error

        for current, dirs, files in os.walk(source, onerror=fail, followlinks=False):
            current = Path(current)
            dirs[:] = [name for name in dirs if not self.ignored(current / name, directory=True)
                       and not (current / name).is_symlink()]
            for name in files:
                path = current / name
                if self.ignored(path) or path.is_symlink() or not path.is_file():
                    continue
                relative = path.relative_to(source)
                if not safe_source_path(relative.as_posix()):
                    raise ValueError("项目文件路径超出交付限制")
                size = path.stat().st_size
                count += 1
                total += size
                if size > MAX_FILE_BYTES or count > MAX_FILES or total > MAX_PROJECT_BYTES:
                    raise RuntimeError(f"文件大小、数量或项目容量超限: {path.name}")
                yield path, relative, size

    def hashes(self, source):
        result = {}
        for path, relative, _ in self.files(source):
            if is_env_template(path.name):
                result[relative.as_posix()] = hashlib.sha256(read_env_template(path)).hexdigest()
            else:
                with path.open("rb") as handle:
                    result[relative.as_posix()] = hashlib.file_digest(handle, "sha256").hexdigest()
        return result

    @staticmethod
    def fingerprint(hashes):
        return hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def copy_project(self, source, destination, *, include=None):
        source = Path(source).resolve()
        destination = Path(destination).resolve()
        if destination.is_relative_to(source) or source.is_relative_to(destination):
            raise ValueError("源目录与目标目录重叠")
        destination.mkdir(parents=True, exist_ok=True)
        total = count = 0
        for path, relative, size in self.files(source):
            if include is not None and not include(relative):
                continue
            if path.stat().st_nlink != 1 or path.resolve() != path:
                raise PermissionError('工作区不接受链接源文件')
            target = destination / relative
            if target.resolve() != target or target.is_symlink():
                raise PermissionError("工作区包含链接")
            target.parent.mkdir(parents=True, exist_ok=True)
            if is_env_template(path.name):
                data = read_env_template(path)
                with target.open('xb') as output:
                    output.write(data)
                size = len(data)
            else:
                shutil.copy2(path, target)
            total += size
            count += 1
        return {"files": count, "bytes": total, "destination": str(destination)}
