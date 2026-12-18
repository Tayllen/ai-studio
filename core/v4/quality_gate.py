import json
import uuid
import time

from pathlib import Path

from core.v4.config import ARCHIVE_LOG_DIR
from core.v4.build_engine import BuildEngine
from core.v4.project_detector import ProjectDetector
from core.v4.workspace_manager import WorkspaceManager
from core.v4 import assurance
from core.v4.test_engine import TestEngine
from core.v4.requirement_gate import approved_rules, evaluate


def missing_environment(report):
    if report.get("environment_unavailable"):
        return True
    # Both engines already classified failures. Build stores counts; tests store diagnoses.
    types = set(report.get("error_counts", {}))
    types.update((m.get("diagnosis") or {}).get("error_type")
                 for m in report.get("modules", []) if m.get("status") == "failed")
    return bool(types.intersection({"dependency_error", "version_error", "docker_error", "network_error"}))


class QualityGate:

    def __init__(self):

        self.builder = BuildEngine()

        self.tester = TestEngine()

        self.log_root = (
            ARCHIVE_LOG_DIR / "quality"
        )

    def run(self, project_path):

        started = time.monotonic()

        root = Path(project_path).resolve()

        report = {
            "project": str(root),
            "success": False,
            "status": "pending",
            "build": None,
            "tests": None,
        }

        try:
            hashes = WorkspaceManager().hashes(root)
            extra, gaps = assurance.start(root, hashes, ProjectDetector(root).paths())
        except (ValueError, KeyError, OSError, TypeError, AttributeError, RecursionError):
            report.update(status='verification_incomplete', assurance={'status':'blocked', 'blockers':['invalid_mapping']})
            return self.save(report, started)
        physical = extra['targets'] if extra else []
        if extra:
            report['assurance'] = extra
        if gaps or any(row['status'] != 'passed' for row in physical):
            extra.update(status='blocked', blockers=['target_evidence'])
            report.update(status='verification_incomplete', unsupported_targets=gaps)
            return self.save(report, started)

        print(
            "\n===== 第一阶段：真实编译 =====",
            flush=True,
        )

        build = self.builder.build_project(root, native_evidence=physical) if physical else self.builder.build_project(root)

        report["build"] = build

        if not build["success"]:

            report["status"] = ("environment_unavailable" if missing_environment(build)
                                else "verification_incomplete" if build.get("unsupported") or build.get("total") == 0
                                else "build_failed")

            return self.save(report, started)

        print(
            "\n===== 第二阶段：真实测试 =====",
            flush=True,
        )

        tests = self.tester.test_project(root, device_evidence=physical) if physical else self.tester.test_project(root)

        report["tests"] = tests
        rules = approved_rules(root)
        if rules:
            report["test_policy"] = evaluate(rules, tests)

        if not tests["success"]:

            if missing_environment(tests):
                report["status"] = "environment_unavailable"
            elif any(tests.get("counts", {}).get(s) for s in ("no_tests", "unverified", "unsupported")):
                report["status"] = "verification_incomplete"
            else:
                report["status"] = "test_failed" if tests["failed"] else "verification_incomplete"

            return self.save(report, started)

        if rules and report["test_policy"]["status"] != "passed":
            # Incomplete evidence is not a business-code defect. Never send it to AI repair.
            report["status"] = "verification_incomplete"
            return self.save(report, started)

        if extra:
            try:
                evidence = self.log_root / 'screens' / extra['source_sha256']
                proof = assurance.finish(root, hashes, extra, report, evidence)
            except (ValueError, KeyError, OSError, TypeError, AttributeError, RecursionError):
                extra.update(status='blocked', blockers=['invalid_evidence'])
                proof = None
            if not proof:
                missing_env = extra.get('journey',{}).get('status') == 'environment_unavailable'
                report['status'] = 'environment_unavailable' if missing_env else 'verification_incomplete'
                return self.save(report, started)
            report['assurance_proof'] = proof

        report["status"] = "passed"

        report["success"] = True

        return self.save(report, started)

    def save(self, report, started):

        self.log_root.mkdir(
            parents=True,
            exist_ok=True,
        )

        path = self.log_root / (
            "quality-"
            + uuid.uuid4().hex[:12]
            + ".json"
        )

        report["duration"] = round(
            time.monotonic() - started,
            3,
        )

        report["report_path"] = str(path)

        if 'assurance_proof' in report:
            assurance.stamp(report, path.name)
        with path.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        return report


if __name__ == "__main__":

    import argparse

    from core.v4.process_lock import execution_lock

    parser = argparse.ArgumentParser()

    parser.add_argument("project")

    args = parser.parse_args()

    with execution_lock():

        report = QualityGate().run(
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
