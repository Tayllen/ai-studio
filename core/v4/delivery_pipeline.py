import json
import time
import uuid

from pathlib import Path

from core.v4.config import ARCHIVE_LOG_DIR
from core.v4.storage_manager import StorageManager
from core.v4.repair_engine import RepairEngine
from core.v4.artifact_manager import ArtifactManager


class DeliveryPipeline:

    def __init__(
        self,
        repair_engine=None,
    ):

        self.storage = StorageManager()

        self.repair = (
            repair_engine
            if repair_engine is not None
            else RepairEngine()
        )

        self.artifacts = ArtifactManager()

        self.log_root = (
            ARCHIVE_LOG_DIR / "pipeline"
        )

    def save(self, report):

        self.log_root.mkdir(
            parents=True,
            exist_ok=True,
        )

        path = self.log_root / (
            "pipeline-"
            + uuid.uuid4().hex[:12]
            + ".json"
        )

        report["report_path"] = str(path)

        path.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        return report

    def run(self, project_path):

        started = time.monotonic()

        root = Path(project_path).resolve()

        report = {
            "project": str(root),
            "success": False,
            "status": "pending",
        }

        try:

            self.storage.check_ready()

            print(
                "\n===== 自动质量验收及AI修复 =====",
                flush=True,
            )

            repair = self.repair.run(root)

            report["repair_report"] = repair.get(
                "report_path"
            )

            report["repair_status"] = repair["status"]

            if not repair["success"]:

                report["status"] = "quality_failed"

            else:

                print(
                    "\n===== 自动项目交付 =====",
                    flush=True,
                )

                delivery = self.artifacts.deliver(
                    root,
                    repair,
                )

                report["delivery"] = delivery

                report["success"] = delivery["success"]

                report["status"] = delivery["status"]

        except Exception as error:

            report["status"] = "pipeline_failed"

            report["error"] = str(error)

        report["duration"] = round(
            time.monotonic() - started,
            3,
        )

        return self.save(report)


if __name__ == "__main__":

    import argparse

    from core.v4.process_lock import execution_lock

    parser = argparse.ArgumentParser()

    parser.add_argument("project")

    args = parser.parse_args()

    root = Path(args.project).resolve()

    with execution_lock():

        with execution_lock(root / ".v3.lock"):

            report = DeliveryPipeline().run(root)

    print(json.dumps(
        report,
        ensure_ascii=False,
        indent=2,
    ))

    raise SystemExit(
        0 if report["success"] else 1
    )
