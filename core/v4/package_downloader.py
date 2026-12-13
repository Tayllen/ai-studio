import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid

from pathlib import Path

from core.v4.config import DATA_DIR
from core.v4.sandbox import DockerSandbox
from core.v4.image_manager import ImageManager
from core.v4.storage_manager import StorageManager
from core.v4.package_manager import DependencyManager


CACHE_ROOT = DATA_DIR / "cache" / "python"

PACKAGE_PATTERN = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_.-]*"
    r"==[A-Za-z0-9][A-Za-z0-9_.+!-]*"
)

MAX_DOWNLOAD_BYTES = 1024 ** 3
MAX_PACKAGES = 100


class PythonPackageDownloader:

    def __init__(self):

        self.sandbox = DockerSandbox()
        self.images = ImageManager()
        self.storage = StorageManager()

        self.cache_root = CACHE_ROOT.resolve()

        self.cache_root.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.lock_path = (
            self.cache_root / ".download.lock"
        )

    @staticmethod
    def read_requirements(path):

        path = Path(path)

        if path.is_symlink():
            raise PermissionError("禁止依赖文件链接")

        if path.stat().st_size > 65536:
            raise ValueError("依赖文件过大")

        packages = []

        for line in path.read_text(
            encoding="utf-8"
        ).splitlines():

            line = line.strip()

            if not line or line.startswith("#"):
                continue

            if not PACKAGE_PATTERN.fullmatch(line):

                raise ValueError(
                    f"不允许的依赖格式: {line}"
                )

            packages.append(line)

        packages = sorted(set(packages))

        if len(packages) > MAX_PACKAGES:
            raise ValueError("依赖数量超过限制")

        return packages

    @staticmethod
    def sha256(path):

        digest = hashlib.sha256()

        with Path(path).open("rb") as file:

            for block in iter(
                lambda: file.read(1024 * 1024),
                b"",
            ):
                digest.update(block)

        return digest.hexdigest()

    @classmethod
    def validate_cache(cls, root):

        if root.is_symlink():
            return False

        manifest = root / "manifest.json"

        if manifest.is_symlink() or not manifest.is_file():
            return False

        try:

            data = json.loads(
                manifest.read_text(encoding="utf-8")
            )

            wheels = data["wheels"]
            if not isinstance(wheels, dict) or not wheels:
                return False

            for filename, digest in wheels.items():

                if Path(filename).name != filename:
                    return False

                if not filename.endswith(".whl"):
                    return False

                path = root / filename

                if path.is_symlink():
                    return False

                if not path.is_file():
                    return False

                if cls.sha256(path) != digest:
                    return False

            actual = {
                item.name
                for item in root.glob("*.whl")
            }

            return actual == set(wheels)

        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
        ):
            return False

    @staticmethod
    def fingerprint(packages, image_id):
        return hashlib.sha256(
            json.dumps(
                {
                    "packages": packages,
                    "image_id": image_id,
                    "platform": "linux/amd64",
                },
                sort_keys=True,
            ).encode()
        ).hexdigest()

    def ensure(self, requirements_path):

        packages = self.read_requirements(
            requirements_path
        )

        if not packages:

            return {
                "status": "no_dependencies",
                "packages": [],
            }

        self.storage.check_ready()

        image = self.images.ensure("python")

        image_id = image["id"]

        fingerprint = self.fingerprint(packages, image_id)
        target = self.cache_root / fingerprint

        with self.lock_path.open("a+") as lock:

            fcntl.flock(
                lock.fileno(),
                fcntl.LOCK_EX,
            )

            try:

                if self.validate_cache(target):

                    return {
                        "status": "cache_hit",
                        "cache_path": str(target),
                        "packages": packages,
                        "image_id": image_id,
                    }

                if target.exists():

                    raise RuntimeError(
                        "发现损坏的依赖缓存，请人工检查"
                    )

                self.storage.check_ready()

                status = DependencyManager().cache_status()

                if status["budget_exceeded"]:

                    raise RuntimeError(
                        "依赖缓存超过容量预算"
                    )

                return self.download(
                    packages,
                    image_id,
                    target,
                )

            finally:

                fcntl.flock(
                    lock.fileno(),
                    fcntl.LOCK_UN,
                )

    def download(self, packages, image_id, target):

        name = (
            "agent-v4-download-"
            + uuid.uuid4().hex[:12]
        )

        temporary = Path(
            tempfile.mkdtemp(
                prefix=".download-",
                dir=self.cache_root,
            )
        )

        try:

            args = [
                "run",
                "--rm",
                "--name", name,
                "--label",
                "ai-studio.dependency=v4",

                "--pull=never",
                "--network=bridge",

                "--read-only",
                "--cap-drop=ALL",

                "--security-opt",
                "no-new-privileges:true",

                "--cpus", "2",
                "--memory", "2048m",
                "--memory-swap", "2048m",
                "--pids-limit", "128",

                "--tmpfs",
                "/tmp:rw,nosuid,nodev,size=256m",

                "--env", "HOME=/tmp",
                "--env", "PIP_CONFIG_FILE=/dev/null",
                "--env", "PIP_DISABLE_PIP_VERSION_CHECK=1",

                "--mount",
                (
                    f"type=bind,"
                    f"source={temporary},"
                    f"target=/downloads"
                ),

                "--entrypoint", "python",

                image_id,

                "-m", "pip",
                "--isolated",

                "download",

                "--index-url",
                "https://pypi.org/simple",

                "--only-binary=:all:",
                "--no-cache-dir",

                "--dest", "/downloads",

                *packages,
            ]

            print(
                "[依赖下载]",
                ", ".join(packages),
                flush=True,
            )

            try:

                result = self.sandbox.docker(
                    args,
                    timeout=600,
                )

            finally:

                self.sandbox.cleanup(name)

            if result.returncode != 0:

                raise RuntimeError(
                    "依赖下载失败:\n"
                    + result.stderr
                )

            wheels = {}
            total_bytes = 0

            for path in temporary.iterdir():

                if (
                    path.is_symlink()
                    or not path.is_file()
                    or path.suffix != ".whl"
                ):

                    raise RuntimeError(
                        "下载目录出现非Wheel文件"
                    )

                total_bytes += path.stat().st_size

                wheels[path.name] = self.sha256(path)

            if not wheels:

                raise RuntimeError("没有下载到依赖")

            if total_bytes > MAX_DOWNLOAD_BYTES:

                raise RuntimeError(
                    "单次下载超过1GB"
                )

            self.storage.check_ready()

            manifest = {
                "packages": packages,
                "image_id": image_id,
                "wheels": wheels,
                "total_bytes": total_bytes,
            }

            (temporary / "manifest.json").write_text(
                json.dumps(
                    manifest,
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            os.replace(temporary, target)

            return {
                "status": "downloaded",
                "cache_path": str(target),
                **manifest,
            }

        finally:

            if temporary.exists():

                shutil.rmtree(temporary)
