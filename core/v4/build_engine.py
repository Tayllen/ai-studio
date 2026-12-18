from core.v4.module_workspace import in_module, stage
from core.v4.diagnostics_engine import DiagnosticsEngine
import json
import uuid
import time

from pathlib import Path
from dataclasses import asdict

from core.v4.config import ARCHIVE_LOG_DIR
from core.v4.project_detector import ProjectDetector
from core.v4.image_manager import ImageManager
from core.v4.sandbox_executor import SandboxExecutor
from core.v4.storage_manager import StorageManager
from core.v4.run_control import boundary
from core.v4.workspace_manager import WorkspaceManager
from core.v4.build_registry import get_build_config
from core.v4.acceptance import local_image, Unavailable
from core.v4.offline_env import prepare_command


class BuildEngine:

    def __init__(self):

        self.images = ImageManager()

        self.executor = SandboxExecutor()

        self.storage = StorageManager()

        self.workspace = WorkspaceManager()

        self.log_root = (
            ARCHIVE_LOG_DIR / "build"
        )

    def build_module(self, module):

        started = time.monotonic()

        language = module["language"]

        source = Path(module["path"]).resolve()

        config = get_build_config(language)

        report = {
            "language": language,
            "source": str(source),
            "relative_path": module["relative_path"],
            "kind": module.get("kind", "application"),
            "status": "pending",
            "success": False,
            "verification": config.get("verification"),
        }

        if not config["enabled"]:

            report["status"] = "unsupported"

            report["error"] = (
                "该语言的完整构建环境尚未启用"
            )

            return report

        if module.get('kind') == 'flutter_native' and not module.get('native_verified'):
            report.update(status='unsupported', error='缺少 Flutter Web 入口，不能替代原生构建')
            return report

        try:

            self.storage.check_ready()

            # 当前 Go 构建仅支持无外部依赖，
            # 或依赖已经由受控机制准备好的项目。
            image = local_image(self.images, language)

            task_id = (
                "build-"
                + language
                + "-"
                + uuid.uuid4().hex[:12]
            )

            workspace = (
                self.executor.sandbox
                .prepare_workspace(task_id)
            )

            copied, cwd = stage(self.workspace, module, workspace)
            command = config['command']
            if language == 'flutter' and module.get('kind') in ('package', 'flutter_native'):
                if not any((cwd / 'lib').rglob('*.dart')):
                    raise Unavailable('Flutter 共享包缺少可分析的 lib 源码')
                command = ['flutter', 'analyze', '--no-pub', 'lib']
                report['verification'] = ('native_receipt_and_analysis' if module.get('native_verified') else 'package_analysis')

            # PHP lint：发现任何语法错误立即返回失败
            if language == "php":

                command = [
                    "sh",
                    "-c",
                    """
                    set -eu
                    find . -type f -name '*.php' \
                      -exec sh -c '
                        for file do
                          php -l "$file" || exit 1
                        done
                      ' sh {} +
                    """,
                ]

            # 禁止 Go 自动下载工具链或模块
            if language == "go":

                command = [
                    "env",
                    "GOTOOLCHAIN=local",
                    "GOTMPDIR=/workspace",
                    "GOPROXY=off",
                    "GOSUMDB=off",
                    "GOCACHE=/workspace/.go-cache",
                    "GOMODCACHE=/workspace/.go-mod-cache",
                    *command,
                ]

            command = prepare_command(language, cwd, image['id'], command, sandbox_root=workspace)
            command = in_module(command, workspace, cwd)
            result = self.executor.execute(
                task_id=task_id,
                image=image["image"],
                command=command,
                role=config["role"],
                timeout=config["timeout"],
            )

            report.update({
                "task_id": task_id,
                "workspace": str(workspace),
                "work_subdir": cwd.relative_to(workspace).as_posix(),
                "copied": copied,
                "image_id": image["id"],
                "command": command,
                "status": (
                    "passed"
                    if result.success
                    else "failed"
                ),
                "success": result.success,
                "result": asdict(result),
            })

        except Unavailable as error:
            report.update(status="environment_unavailable", error=str(error))

        except Exception as error:

            report["status"] = "failed"

            report["error"] = str(error)

        report["duration"] = round(
            time.monotonic() - started,
            3,
        )

        return report

    def build_project(self, project_path, *, native_evidence=()):

        self.storage.check_ready()

        root = Path(project_path).resolve()

        modules = ProjectDetector(root).detect()

        reports = []

        for module in modules:
            boundary('building', 'build:' + module['language'] + ':' + module['relative_path'])

            print(
                "[构建模块]",
                module["language"],
                module["relative_path"],
                flush=True,
            )

            if module.get('kind') == 'flutter_native':
                module['native_verified'] = any(r['role'] in ('android','ios') and r['status'] == 'passed'
                                                and r['target'] == module['relative_path'] for r in native_evidence)
            report = self.build_module(module)

            reports.append(report)
            boundary()

            print(
                "[构建结果]",
                report["status"],
                flush=True,
            )

        report = {
            "project": str(root),
            "total": len(reports),
            "passed": sum(
                item["status"] == "passed"
                for item in reports
            ),
            "failed": sum(
                item["status"] == "failed"
                for item in reports
            ),
            "unsupported": sum(
                item["status"] == "unsupported"
                for item in reports
            ),
            "success": bool(reports) and all(
                item["success"]
                for item in reports
            ),
            "modules": reports,
            "environment_unavailable": sum(
                item["status"] == "environment_unavailable" for item in reports
            ),
        }

        self.log_root.mkdir(
            parents=True,
            exist_ok=True,
        )

        log_path = self.log_root / (
            "build-"
            + uuid.uuid4().hex[:12]
            + ".json"
        )

        report["report_path"] = str(log_path)

        diagnostics = DiagnosticsEngine()

        diagnosis = diagnostics.analyze_build(report)

        diagnostic_path = diagnostics.save(diagnosis)

        report["diagnostics_path"] = str(diagnostic_path)

        report["repairable_modules"] = diagnosis[
            "repairable_modules"
        ]

        report["error_counts"] = diagnosis[
            "error_counts"
        ]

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

        report = BuildEngine().build_project(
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
