from core.v4.test_scope import resolve_test_modules
import json
import time
import uuid
import re

from pathlib import Path
from dataclasses import asdict

from core.v4.config import ARCHIVE_LOG_DIR
from core.v4.image_manager import ImageManager
from core.v4.project_detector import ProjectDetector
from core.v4.sandbox_executor import SandboxExecutor
from core.v4.workspace_manager import WorkspaceManager
from core.v4.storage_manager import StorageManager
from core.v4.diagnostics_engine import DiagnosticsEngine

from core.v4.test_registry import get_test_config
from core.v4.test_detector import TestDetector


class TestEngine:

    def __init__(self):

        self.images = ImageManager()
        self.executor = SandboxExecutor()
        self.workspace = WorkspaceManager()
        self.storage = StorageManager()
        self.detector = TestDetector()
        self.diagnostics = DiagnosticsEngine()

        self.log_root = ARCHIVE_LOG_DIR / "tests"

    def test_module(self, module):

        started = time.monotonic()

        language = module["language"]

        source = Path(module["path"]).resolve()

        config = get_test_config(language)

        report = {
            "language": language,
            "source": str(source),
            "relative_path": module["relative_path"],
            "success": False,
            "status": "pending",
        }

        if not config["enabled"]:

            report["status"] = "unsupported"

            return report

        files = self.detector.detect(
            source,
            language,
        )

        report["test_files"] = files

        if not files:

            report["status"] = "no_tests"

            return report

        try:

            self.storage.check_ready()

            image = self.images.ensure(language)

            task_id = (
                "test-"
                + language
                + "-"
                + uuid.uuid4().hex[:12]
            )

            workspace = (
                self.executor.sandbox
                .prepare_workspace(task_id)
            )

            self.workspace.copy_project(
                source,
                workspace,
            )

            command = config["command"]

            if language == "python":

                command = [
                    "python",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests" if (
                        workspace / "tests"
                    ).is_dir() else ".",
                    "-p",
                    "test*.py",
                    "-v",
                ]

            result = self.executor.execute(
                task_id=task_id,
                image=image["image"],
                command=command,
                role=config["role"],
                timeout=config["timeout"],
            )

            output = (
                result.stdout
                + "\n"
                + result.stderr
            )

            success = result.success

            status = (
                "passed" if success else "failed"
            )

            # 防止 unittest 执行了0个测试，
            # 却返回退出码0。

            if language == "python":

                match = re.search(
                    r"Ran (\d+) tests?",
                    output,
                )

                if match:

                    count = int(match.group(1))

                    report["test_count"] = count

                    if count == 0:

                        success = False

                        status = "no_tests"

                elif success:

                    success = False

                    status = "unverified"

            # Go 的成功退出不一定意味着
            # 实际执行了测试函数。

            if language == "go" and success:

                if "=== RUN" not in output:

                    success = False

                    status = "no_tests"

            report.update({
                "task_id": task_id,
                "workspace": str(workspace),
                "framework": config["framework"],
                "command": command,
                "image_id": image["id"],
                "status": status,
                "success": success,
                "result": asdict(result),
            })

            if status == "failed":

                report["diagnosis"] = (
                    self.diagnostics.analyze_module(
                        report
                    )
                )

        except Exception as error:

            report["status"] = "failed"

            report["error"] = str(error)

            report["diagnosis"] = (
                self.diagnostics.analyze_module(
                    report
                )
            )

        report["duration"] = round(
            time.monotonic() - started,
            3,
        )

        return report

    def test_project(self, project_path):

        self.storage.check_ready()

        root = Path(project_path).resolve()

        modules = ProjectDetector(root).detect()

        modules = resolve_test_modules(
            root,
            modules,
        )

        reports = []

        for module in modules:

            print(
                "[测试模块]",
                module["language"],
                module["relative_path"],
                flush=True,
            )

            report = self.test_module(module)

            reports.append(report)

            print(
                "[测试结果]",
                report["status"],
                flush=True,
            )

        counts = {}

        for report in reports:

            status = report["status"]

            counts[status] = (
                counts.get(status, 0) + 1
            )

        report = {
            "project": str(root),
            "total": len(reports),
            "counts": counts,
            "passed": counts.get("passed", 0),
            "failed": counts.get("failed", 0),
            "no_tests": counts.get("no_tests", 0),
            "unsupported": counts.get("unsupported", 0),
            "success": bool(reports) and all(
                item["success"]
                for item in reports
            ),
            "modules": reports,
        }

        self.log_root.mkdir(
            parents=True,
            exist_ok=True,
        )

        log_path = self.log_root / (
            "test-"
            + uuid.uuid4().hex[:12]
            + ".json"
        )

        report["report_path"] = str(log_path)

        log_path.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        return report


if __name__ == "__main__":

    import argparse

    from core.v4.process_lock import execution_lock

    parser = argparse.ArgumentParser()

    parser.add_argument("project")

    args = parser.parse_args()

    with execution_lock():

        report = TestEngine().test_project(
            args.project
        )

        print(json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
        ))

    raise SystemExit(
        0 if report["success"] else 1
    )
