"""V4 项目图的隔离回归：不访问实际模型、容器、任务库或正式交付区。"""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import main_v4
from dashboard.backend.worker import development
from workflows import dev_workflow_v4 as workflow


def task(name, role, path, *dependencies):
    return dict(
        id=name, title=name, description=name, role=role,
        dependencies=list(dependencies), deliverables=[path],
    )


class ProjectGraphTests(unittest.TestCase):
    def setUp(self):
        workspace = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(development, "WORKSPACE", workspace))
        self.storage = self.enterContext(patch.object(workflow.StorageManager, "check_ready"))
        self.pipeline = self.enterContext(patch.object(workflow, "DeliveryPipeline"))
        self.deliver = self.pipeline.return_value.run
        self.deliver.return_value = {"success": True, "status": "delivered"}
        self.enterContext(patch.object(workflow.LimitedModelRouter, "invoke", self.reply))
        self.calls = []
        self.stages = []
        self.fail_role = None
        # 故意打乱顺序；短分支 api 和长分支 design -> web 必须汇合一次。
        self.plan = {"tasks": [
            task("test", "tester", "tests/test_api.py", "api", "web"),
            task("web", "frontend_web", "frontend/web/index.html", "design"),
            task("api", "backend", "backend/api.py"),
            task("design", "designer", "design/ui.md"),
        ]}
        self.job = {
            "id": "job_0123456789abcdef", "project_id": None,
            "plan": self.plan, "requirement": "离线回归",
        }
        self.adapter = development.DevelopmentAdapter()
        self.root = self.adapter.initialize_project(self.job)
        self.store = workflow.TaskStore(self.root)

    def reply(self, role, prompt):
        self.calls.append(role)
        if role == self.fail_role:
            raise RuntimeError("模拟模型调用失败")
        current = next(t for t in self.plan["tasks"] if t["role"] == role)
        return json.dumps({"files": [{
            "path": current["deliverables"][0], "content": "# offline\n",
        }]})

    def worker(self):
        return self.adapter.execute(self.job, self.root, self.stages.append)

    def test_uneven_join_and_single_delivery(self):
        report = self.worker()
        self.assertTrue(report["success"])
        self.assertEqual(report["project_id"], self.root.name)
        self.assertEqual(report["status"], "delivered")
        self.assertEqual(self.stages, ["developing", "verifying"])
        self.assertEqual(self.calls[-1], "tester")
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.store.summary(), {"completed": 4})
        self.deliver.assert_called_once_with(self.root)

    def test_failure_blocks_descendants_not_siblings_and_worker_retries(self):
        self.fail_role = "designer"
        report = self.worker()
        self.assertFalse(report["success"])
        self.assertEqual(report["status"], "generation_failed")
        self.assertEqual(self.stages, ["developing"])
        self.assertEqual(self.store.summary(), {"completed": 1, "failed": 1, "blocked": 2})
        self.assertCountEqual(self.calls, ["designer", "backend"])
        self.pipeline.assert_not_called()

        self.fail_role = None
        self.assertTrue(self.worker()["success"])
        self.assertEqual(self.calls.count("backend"), 1)
        self.assertEqual(self.calls.count("designer"), 2)
        self.assertEqual(self.store.summary(), {"completed": 4})
        self.deliver.assert_called_once_with(self.root)

    def test_cli_retry_is_opt_in_and_quality_failure_is_not_success(self):
        self.store.set_status("design", "failed", error="模拟失败")
        self.assertFalse(main_v4.execute_project(self.root))
        self.assertEqual(self.calls, ["backend"])
        self.pipeline.assert_not_called()
        self.deliver.return_value = {"success": False, "status": "quality_failed"}
        self.assertFalse(main_v4.execute_project(self.root, retry_failed=True))
        self.deliver.assert_called_once_with(self.root)
        self.assertEqual(self.store.summary(), {"completed": 4})
        self.assertEqual(self.calls.count("backend"), 1)

    def test_interrupted_claim_is_recovered(self):
        self.assertTrue(self.store.claim_task("api"))
        self.assertTrue(main_v4.execute_project(self.root))
        attempts = {t["id"]: t["attempts"] for t in self.store.get_tasks()}
        self.assertEqual(attempts["api"], 2)
        self.assertEqual(self.calls.count("backend"), 1)
        self.deliver.assert_called_once_with(self.root)

    def test_executor_exception_is_recorded(self):
        with patch.object(workflow.TaskExecutor, "execute", side_effect=RuntimeError("crash")):
            self.assertFalse(self.worker()["success"])
        self.assertEqual(self.store.summary(), {"failed": 2, "blocked": 2})
        self.pipeline.assert_not_called()

    def test_plan_mismatch_is_rejected_before_dispatch(self):
        self.store.set_status("design", "failed", error="保留错误记录")
        self.assertTrue(self.store.claim_task("api"))
        before = self.store.get_tasks()
        self.plan["tasks"][0]["dependencies"] = ["api"]
        with self.assertRaisesRegex(ValueError, "已审批方案"):
            self.worker()
        self.assertEqual(self.store.get_tasks(), before)
        self.assertEqual(self.stages, [])
        self.assertEqual(self.calls, [])
        self.pipeline.assert_not_called()

    def test_invalid_concurrency_and_cycle_are_rejected(self):
        for limit in (0, workflow.MAX_WORKERS + 1):
            with self.assertRaises(ValueError):
                workflow.run_workflow(self.root, self.store, self.plan, "", max_workers=limit)
        self.plan["tasks"][-1]["dependencies"] = ["test"]
        with self.assertRaisesRegex(ValueError, "循环依赖"):
            workflow.run_workflow(self.root, self.store, self.plan, "")
        self.assertEqual(self.calls, [])
        self.pipeline.assert_not_called()

    def test_storage_guard_stops_dispatch(self):
        self.storage.side_effect = RuntimeError("磁盘未就绪")
        with self.assertRaisesRegex(RuntimeError, "磁盘未就绪"):
            workflow.run_workflow(self.root, self.store, self.plan, "")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.summary(), {"pending": 4})
        self.pipeline.assert_not_called()

    def test_long_chain_exceeds_default_graph_step_limit(self):
        store = workflow.TaskStore(self.root.parent / "chain")
        tasks = []
        for index in range(100):
            item = task(str(index), "backend", f"backend/m{index}.py")
            if index:
                item["dependencies"] = [str(index - 1)]
            tasks.append(item)
            store.add_task(item)

        def execute(executor, current, plan, requirement):
            if not executor.store.claim_task(current["id"]):
                return False
            executor.store.set_status(current["id"], "completed")
            return True

        with patch.object(workflow.TaskExecutor, "execute", execute):
            self.assertTrue(workflow.run_workflow(store.root, store, {"tasks": tasks}, ""))
        self.assertEqual(store.summary(), {"completed": 100})
        self.pipeline.assert_not_called()


if __name__ == "__main__":
    unittest.main()
