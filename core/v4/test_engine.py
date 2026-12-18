from core.v4.module_workspace import in_module, stage
from core.v4.test_scope import resolve_test_modules, external_tests, copy_external_tests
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
from core.v4.run_control import boundary
from core.v4.unittest_evidence import parse_unittest_evidence
from core.v4.diagnostics_engine import DiagnosticsEngine

from core.v4.test_registry import get_test_config
from core.v4.acceptance import local_image, Unavailable
from core.v4.offline_env import prepare_command, executed_tests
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
            "kind": module.get("kind", "application"),
            "success": False,
            "status": "pending",
        }

        if not config["enabled"]:

            report["status"] = "unsupported"

            return report

        report['suite'] = module.get('suite', 'unit')
        if module.get('harness'):
            report['harness'] = module['harness']
        extra = external_tests(module)
        if 'assigned_tests' in module:
            report['test_files'] = module['assigned_tests']
        else:
            report['test_files'] = self.detector.detect(source, language) + ['external/' + p for p in extra]
        if module.get('unavailable'):
            report.update(status='unverified', error=module['unavailable'])
            return report
        if not report['test_files']:
            report['status'] = 'no_tests'
            return report

        try:

            self.storage.check_ready()

            runner = "python" if language == "static_web" else language
            image = local_image(self.images, runner)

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

            _, cwd = stage(self.workspace, module, workspace, testing=True, extra=extra)
            command = config["command"]

            if runner == "python":
                # An explicit file list prevents nested discovery from skipping one
                # scope or letting an unrelated package's tests satisfy this one.
                if module.get('assigned_tests'):
                    origin = Path(module['project_root']) if module.get('project_suite') else source
                    names = []
                    report['unittest_modules'] = {}
                    for name in module['assigned_tests']:
                        file = Path(module['project_root']) / name
                        if extra and file.is_relative_to(module['external_tests']):
                            rel = Path('tests') / file.relative_to(module['external_tests'])
                        else:
                            rel = file.relative_to(origin)
                        parent = (workspace / rel).parent
                        while parent != workspace:
                            init = parent / '__init__.py'
                            if not init.exists():
                                init.touch(exist_ok=False)
                            parent = parent.parent
                        names.append('./' + rel.as_posix())
                        report['unittest_modules'][name] = '.'.join(rel.with_suffix('').parts)
                    command = ['python', '-m', 'unittest', '-v', *names]
                else:
                    start = 'tests' if (workspace / 'tests').is_dir() else '.'
                    command = ['python', '-m', 'unittest', 'discover', '-s', start, '-p', 'test*.py', '-v']

            command = prepare_command(language, cwd, image['id'], command, testing=True, sandbox_root=workspace)
            command = in_module(command, workspace, cwd)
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

            if runner == "python":

                runs = re.findall(r"^Ran ([0-9]{1,9}) tests?\b", output, re.MULTILINE)
                evidence = parse_unittest_evidence(output) if success else None
                if evidence is not None:
                    report["case_evidence"] = evidence
                if success and runs:
                    skipped = re.findall(r"^OK \(skipped=([0-9]{1,9})\b", output, re.MULTILINE)
                    count = int(runs[-1]) - (int(skipped[-1]) if skipped else 0)
                    if evidence is not None:
                        count = evidence["passed_tests"]
                    report["test_count"] = max(0, count)
                    if count <= 0:
                        success = False
                        status = "no_tests"
                elif success:
                    success = False
                    status = "unverified"

            # Go 的成功退出不一定意味着
            # 实际执行了测试函数。

            if language == "go" and success:
                report["test_count"] = len(re.findall(r"^--- PASS: ", output, re.MULTILINE))
                if not report["test_count"]:

                    success = False

                    status = "no_tests"

            if success and language == "php":
                report["test_count"] = output.splitlines().count("STUDIO_PHP_TEST_PASSED")
                if not report["test_count"]:
                    success = False
                    status = "unverified"

            if success and language in {"java_maven", "java_gradle", "nodejs", "rust", "flutter"}:
                count = executed_tests(language, output)
                report["test_count"] = count
                if count is None or count <= 0:
                    success = False
                    status = "unverified" if count is None else "no_tests"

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

        except Unavailable as error:
            report.update(status="environment_unavailable", error=str(error))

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

    def test_project(self, project_path, *, device_evidence=()):

        self.storage.check_ready()

        root = Path(project_path).resolve()

        modules = ProjectDetector(root).detect()

        modules = resolve_test_modules(
            root,
            modules,
        )

        reports = []

        for module in modules:
            boundary('testing', 'test:' + module['language'] + ':' + module['relative_path'] + ':' + module.get('suite', 'unit'))

            print(
                "[测试模块]",
                module["language"],
                module["relative_path"],
                flush=True,
            )

            report = None
            if module.get('suite') == 'device' and device_evidence:
                from core.v4.target_matrix import device_result
                report = device_result(module, device_evidence)
            if report is None:
                report = self.test_module(module)

            reports.append(report)
            boundary()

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
            "environment_unavailable": counts.get("environment_unavailable", 0),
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
