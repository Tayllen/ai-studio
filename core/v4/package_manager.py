import hashlib
import json
import re
import shutil

from pathlib import Path

from core.v4.config import BASE_DIR, DATA_DIR
from core.v4.dependency_registry import (
    get_dependency_config,
)


CACHE_DIR = DATA_DIR / "cache"

DEPENDENCY_WORK_DIR = (
    BASE_DIR / "workspace" / "dependencies"
)

CACHE_WARNING_GB = 20
CACHE_BUDGET_GB = 40

MAX_MANIFEST_BYTES = 5 * 1024 * 1024


class DependencyManager:

    def __init__(self):

        self.cache_dir = CACHE_DIR.resolve()
        self.work_dir = DEPENDENCY_WORK_DIR.resolve()

        self.work_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

    def inspect(self, project_path, language, *, project_root=None):

        root = Path(project_path).resolve()

        if not root.is_dir():

            raise ValueError(
                f"项目目录不存在: {root}"
            )

        config = get_dependency_config(language)

        manifests = []
        lockfiles = []

        for name in config["manifest"]:

            path = root / name

            if path.is_file() and not path.is_symlink():

                manifests.append(name)

        for name in config["lockfiles"]:

            path = root / name

            if path.is_file() and not path.is_symlink():

                lockfiles.append(name)

        digest = hashlib.sha256()

        digest.update(language.encode())

        for name in sorted(manifests + lockfiles):

            path = root / name

            if path.stat().st_size > MAX_MANIFEST_BYTES:

                raise ValueError(
                    f"依赖文件过大: {name}"
                )

            digest.update(name.encode())

            digest.update(b"\0")

            digest.update(path.read_bytes())

            digest.update(b"\0")

        if project_root is not None and language in ('flutter', 'nodejs'):
            # Relative package paths survive staging. Invalidate cached dependencies
            # when any reachable package's manifest/lock changes, not on source edits.
            from core.v4.local_packages import local_packages
            project = Path(project_root).resolve()
            for package in local_packages(project, root, language):
                for name in sorted(config['manifest'] + config['lockfiles']):
                    file = package / name
                    if file.is_symlink():
                        raise ValueError('依赖清单不允许链接')
                    if not file.is_file():
                        continue
                    if file.stat().st_size > MAX_MANIFEST_BYTES:
                        raise ValueError('本地依赖文件过大')
                    digest.update(file.relative_to(project).as_posix().encode() + b'\0')
                    digest.update(file.read_bytes() + b'\0')

        fingerprint = digest.hexdigest()

        cache_path = None

        if config["cache"]:

            cache_path = (
                self.cache_dir
                / config["cache"]
                / fingerprint
            )

        return {
            "language": language,
            "manager": config["manager"],
            "project_path": str(root),
            "manifests": manifests,
            "lockfiles": lockfiles,
            "fingerprint": fingerprint,
            "requires_dependency_analysis": bool(manifests),
            "cache_path": (
                str(cache_path)
                if cache_path else None
            ),
            "timeout": config["timeout"],
        }

    def cache_status(self):

        root = self.cache_dir

        if not root.is_dir():

            raise RuntimeError(
                f"缓存目录不存在: {root}"
            )

        if not Path("/mnt/e").is_mount():

            raise RuntimeError("E盘未挂载")

        total = 0
        languages = {}

        for folder in root.iterdir():

            if (
                folder.is_symlink()
                or not folder.is_dir()
            ):
                continue

            size = 0

            for path in folder.rglob("*"):

                try:

                    if (
                        path.is_file()
                        and not path.is_symlink()
                    ):

                        size += path.stat().st_size

                except FileNotFoundError:

                    continue

            languages[folder.name] = round(
                size / 1024**2,
                2,
            )

            total += size

        total_gb = total / 1024**3

        return {
            "cache_dir": str(root),
            "total_gb": round(total_gb, 3),
            "warning_gb": CACHE_WARNING_GB,
            "budget_gb": CACHE_BUDGET_GB,
            "warning": total_gb >= CACHE_WARNING_GB,
            "budget_exceeded": total_gb >= CACHE_BUDGET_GB,
            "drive_free_gb": round(
                shutil.disk_usage(root).free / 1024**3,
                2,
            ),
            "languages_mb": languages,
        }

    def prepare_workspace(self, task_id):

        if not re.fullmatch(
            r"[A-Za-z0-9_-]+",
            task_id,
        ):

            raise ValueError("非法任务编号")

        path = self.work_dir / task_id

        if path.is_symlink():

            raise PermissionError("禁止链接工作目录")

        path = path.resolve()

        if path.parent != self.work_dir:

            raise PermissionError("依赖工作目录越权")

        path.mkdir(
            parents=True,
            exist_ok=True,
        )

        return path


if __name__ == "__main__":

    manager = DependencyManager()

    print(json.dumps(
        manager.cache_status(),
        ensure_ascii=False,
        indent=2,
    ))
