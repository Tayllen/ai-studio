import hashlib
import json
import shutil
import time
import uuid
import re

from pathlib import Path

from core.v4.config import ARTIFACT_DIR
from core.v4.workspace_manager import WorkspaceManager
from core.v4.storage_manager import StorageManager


class ArtifactManager:

    def __init__(self):

        self.root = ARTIFACT_DIR.resolve()

        self.workspace = WorkspaceManager()

        self.storage = StorageManager()

    def sha256(self, path):

        digest = hashlib.sha256()

        with path.open("rb") as file:

            for block in iter(
                lambda: file.read(1024 * 1024),
                b"",
            ):

                digest.update(block)

        return digest.hexdigest()

    def create_manifest(self, root):

        files = []

        for path in sorted(root.rglob("*")):

            if path.is_symlink():

                raise PermissionError(
                    "交付目录禁止符号链接"
                )

            if not path.is_file():

                continue

            files.append({
                "path": path.relative_to(root).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": self.sha256(path),
            })

        return {
            "created_at": time.strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "total_files": len(files),
            "total_bytes": sum(
                item["bytes"] for item in files
            ),
            "files": files,
        }

    def verify(self, directory):

        root = Path(directory).resolve()

        if not root.is_relative_to(self.root):

            raise PermissionError("交付目录越权")

        manifest = json.loads(
            (root / "manifest.json").read_text(
                encoding="utf-8"
            )
        )

        expected = {}

        for item in manifest["files"]:

            filename = item["path"]

            path = (root / filename).resolve()

            if not path.is_relative_to(root):

                raise PermissionError(
                    "交付清单路径越权"
                )

            if filename in expected:

                raise RuntimeError(
                    "交付清单包含重复文件"
                )

            expected[filename] = item["sha256"]

        actual = {}

        for path in root.rglob("*"):

            if path.is_symlink():

                raise PermissionError(
                    "交付目录包含符号链接"
                )

            if not path.is_file():

                continue

            filename = path.relative_to(root).as_posix()

            if filename == "manifest.json":

                continue

            actual[filename] = self.sha256(path)

        if actual != expected:

            raise RuntimeError(
                "交付物完整性校验失败"
            )

        return True

    def deliver(
        self,
        project_path,
        repair_report,
    ):

        self.storage.check_ready()

        if not repair_report.get("success"):

            raise RuntimeError(
                "项目未通过自动修复及质量验收"
            )

        quality = repair_report.get("quality") or {}

        if (
            not quality.get("success")
            or quality.get("status") != "passed"
            or not (quality.get("build") or {}).get("success")
            or not (quality.get("tests") or {}).get("success")
        ):

            raise RuntimeError(
                "缺少通过的真实构建或测试报告"
            )

        source = Path(project_path).resolve()

        project_id = source.name

        if not re.fullmatch(
            r"[A-Za-z0-9_-]+",
            project_id,
        ):

            raise ValueError("非法项目编号")

        project_dir = self.root / project_id

        if project_dir.is_symlink():

            raise PermissionError("非法交付目录")

        project_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        release_id = (
            "release_"
            + uuid.uuid4().hex[:12]
        )

        target = project_dir / release_id

        staging = project_dir / (
            ".staging_" + release_id
        )

        staging.mkdir(exist_ok=False)

        try:

            copied = self.workspace.copy_project(
                source,
                staging / "source",
            )

            if not copied["files"]:

                raise RuntimeError("没有可交付源文件")

            reports = staging / "reports"

            reports.mkdir()

            # 仅归档必要的验收摘要，
            # 避免直接复制可能包含敏感信息的原始日志。
            summary = {
                "repair_status": repair_report["status"],
                "repair_attempts": repair_report.get(
                    "attempts", 0
                ),
                "quality_status": quality["status"],
                "build_passed": True,
                "tests_passed": True,
                "build_modules": quality["build"].get(
                    "passed", 0
                ),
                "test_modules": quality["tests"].get(
                    "passed", 0
                ),
            }

            (reports / "repair_report.json").write_text(
                json.dumps(
                    summary,
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            (staging / "DELIVERY.md").write_text(
                "# AI Studio V4 Delivery\n\n"
                f"项目编号：{project_id}\n\n"
                f"交付版本：{release_id}\n\n"
                "构建状态：通过\n\n"
                "测试状态：通过\n\n"
                "完整性检查：SHA256\n",
                encoding="utf-8",
            )

            manifest = self.create_manifest(
                staging
            )

            (staging / "manifest.json").write_text(
                json.dumps(
                    manifest,
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            self.verify(staging)

            self.storage.check_ready()

            staging.rename(target)

            self.verify(target)

            return {
                "success": True,
                "status": "delivered",
                "project_id": project_id,
                "release_id": release_id,
                "delivery_path": str(target),
                "files": manifest["total_files"],
                "bytes": manifest["total_bytes"],
            }

        finally:

            if staging.exists():

                shutil.rmtree(staging)
