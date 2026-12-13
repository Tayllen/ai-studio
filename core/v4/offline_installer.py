import shutil
import uuid

from pathlib import Path

from core.v4.config import DATA_DIR
from core.v4.sandbox_executor import SandboxExecutor
from core.v4.package_downloader import (
    PythonPackageDownloader,
)


class PythonOfflineInstaller:

    def __init__(self):

        self.downloader = PythonPackageDownloader()
        self.executor = SandboxExecutor()

    def install_and_run(
        self,
        requirements_path,
        python_code,
    ):

        cache = self.downloader.ensure(
            requirements_path
        )

        task_id = (
            "offline-python-"
            + uuid.uuid4().hex[:12]
        )

        workspace = (
            self.executor.sandbox
            .prepare_workspace(task_id)
        )

        wheel_dir = workspace / "wheels"

        wheel_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        packages = cache["packages"]

        if packages:

            source = Path(
                cache["cache_path"]
            ).resolve()

            allowed_root = (
                DATA_DIR / "cache/python"
            ).resolve()

            if not source.is_relative_to(allowed_root):

                raise PermissionError("缓存目录越权")

            if not self.downloader.validate_cache(source):

                raise RuntimeError("依赖缓存校验失败")

            for path in source.glob("*.whl"):

                shutil.copy2(
                    path,
                    wheel_dir / path.name,
                )

        (workspace / "requirements.txt").write_text(
            "\n".join(packages),
            encoding="utf-8",
        )

        (workspace / "main.py").write_text(
            python_code,
            encoding="utf-8",
        )

        command = [
            "sh",
            "-c",
            """
            set -eu

            python -m venv /workspace/venv

            /workspace/venv/bin/python -m pip \
                --isolated \
                install \
                --no-index \
                --only-binary=:all: \
                --find-links=/workspace/wheels \
                --no-cache-dir \
                -r /workspace/requirements.txt

            /workspace/venv/bin/python \
                -m pip check

            /workspace/venv/bin/python \
                /workspace/main.py
            """,
        ]

        return self.executor.execute(
            task_id=task_id,
            image="python:3.13-slim",
            command=command,
            role="frontend_web",
            timeout=600,
        )
