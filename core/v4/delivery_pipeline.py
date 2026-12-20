import json
import time
import uuid

from pathlib import Path

from core.v4.config import ARCHIVE_LOG_DIR
from core.v4.storage_manager import StorageManager
from core.v4.requirement_gate import approved_rules
from core.v4.repair_engine import RepairEngine
from core.v4 import repair_routing as routing
from providers.failures import stored_issue
from core.v4.artifact_manager import ArtifactManager
from core.v4.process_lock import execution_lock
from core.v4.run_control import StopWorkflow, boundary, current_thread_id


class DeliveryPipeline:

    def __init__(
        self,
        repair_engine=None,
        *, expected_outputs=None, approved_requirement=None, approved_plan=None,
    ):

        self.storage = StorageManager()

        self.repair = repair_engine
        self.expected_outputs = expected_outputs or {}
        self.approved_requirement = approved_requirement
        self.approved_plan = approved_plan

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

    def _execute(self, root, report, *, new_release, revalidate, blockers):
        before = self.artifacts.workspace.hashes(root)
        if not before or any(before.get(k) != v for k, v in self.expected_outputs.items()):
            raise RuntimeError("交付文件与汇总阶段不一致")
        report['routing'] = routing.handoff('approval')
        approved_rules(root, before, expected=self.approved_requirement)
        approved = getattr(self, 'approved_plan', None)
        try:
            routing.ownership(root, before, required=bool(current_thread_id()),
                              approved_plan=approved, outputs=self.expected_outputs)
        except routing.INVALID:
            report.update(status='verification_incomplete', routing=routing.handoff('plan'))
            return
        report['routing'] = routing.handoff('manual')
        if not (new_release or revalidate):
            cached = self.artifacts.lookup(root, before)
            if cached is not None:
                boundary("delivering", "reuse")
                report.update(delivery=cached, success=True, status="delivered", reused=True,
                              routing=routing.handoff("passed"))
                return
        if blockers:
            route = routing.preflight(blockers)
            status = "environment_unavailable" if route["kind"] == "environment" else "verification_incomplete"
            report.update(status=status, routing=route,
                          acceptance={'blockers': {route['kind']: route['reason']}})
            return

        print("\n===== 自动质量验收及AI修复 =====", flush=True)
        if self.repair is None:
            self.repair = RepairEngine()
        boundary()
        verified = []
        if isinstance(self.repair, RepairEngine):
            repair = self.repair.run(root, baseline=before, approved_plan=approved,
                                     expected_outputs=self.expected_outputs, verified_quality=verified)
        else:
            repair = self.repair.run(root)
        boundary()
        report.update(repair_report=repair.get("report_path"), repair_status=repair["status"])
        quality = repair.get("quality") or repair.get("quality_before_rollback") or {}
        fallback = routing.handoff('passed') if repair['success'] else routing.blocker(quality)
        report['routing'] = routing.public_route(repair.get('routing') or fallback)
        quality = routing.quality_summary(quality)
        if quality.get('assurance'):
            extended = quality['assurance']
            report['assurance'] = {'status': extended['status'], 'blockers': extended.get('blockers',[]),
                                   'unmapped': extended.get('trace',{}).get('unmapped',[])}
        if quality.get("test_policy") is not None:
            report["test_policy"] = quality["test_policy"]
        if not repair["success"]:
            history = repair.get("history") or []
            if history and isinstance(history[-1], dict):
                marker = history[-1].get("provider_marker")
                issue = stored_issue(marker) if isinstance(marker, str) else None
                if issue:
                    report["provider_issue"] = issue
            status = repair["status"]
            report["status"] = (status if status in ("environment_unavailable", "verification_incomplete")
                                else "quality_failed")
            return

        changed = repair.get("repair_hashes", {})
        if changed and (repair["status"] != "repaired" or not changed.keys() <= before.keys()):
            raise RuntimeError("修复摘要无效")
        expected = {**before, **changed}
        if self.artifacts.workspace.hashes(root) != expected:
            raise RuntimeError("验收期间源文件被修改，拒绝发布")
        print("\n===== 自动项目交付 =====", flush=True)
        boundary("delivering", "publish")
        # Only the original in-memory quality record can satisfy the signed execution digest.
        private = {**repair, 'quality': verified[0]} if verified else repair
        delivery = self.artifacts.deliver(root, private, hashes=expected, new_release=new_release)
        report.update(delivery=delivery, success=True, status="delivered", reused=delivery["reused"],
                      repair_hashes=changed)

    def run(self, project_path, *, new_release=False, revalidate=False, blockers=None):
        started = time.monotonic()
        root = Path(project_path).resolve()
        report = {"project": str(root), "success": False, "status": "pending",
                  "routing": routing.handoff("environment")}
        if thread := current_thread_id():
            report["thread_id"] = thread
        try:
            self.storage.check_ready()
            report["routing"] = routing.handoff("manual")
            lock = self.artifacts.project_dir(root) / ".delivery.lock"
            if lock.is_symlink():
                raise PermissionError("交付锁禁止使用链接")
            with execution_lock(lock):
                self._execute(root, report, new_release=new_release,
                              revalidate=revalidate, blockers=blockers)

        except StopWorkflow:
            raise
        except Exception:
            if report['routing']['kind'] not in ('environment', 'evidence', 'planning'):
                report['routing'] = routing.handoff('manual')
            report.update(status='pipeline_failed', success=False, error='交付校验或归档失败，请复核。')

        report["duration"] = round(
            time.monotonic() - started,
            3,
        )

        return self.save(report)


if __name__ == "__main__":

    import argparse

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
