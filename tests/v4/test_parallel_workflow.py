"""Offline checks for LangGraph + real TaskExecutor + temporary SQLite."""

import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core.v4.dependency_manager import validate_tasks
from core.v4.storage_manager import StorageManager
from core.v4.task_store import TaskStore
from workflows.dev_workflow_v4 import run_workflow


def make_task(task_id, role, filename, dependencies=None):
    return {
        "id": task_id,
        "role": role,
        "title": task_id,
        "description": "测试任务",
        "dependencies": dependencies or [],
        "deliverables": [filename],
    }


TASKS = [
    make_task("T001", "designer", "design/ui.md"),
    make_task("T002", "frontend_web", "frontend/web/index.html", ["T001"]),
    make_task("T003", "frontend_h5", "frontend/h5/index.html", ["T001"]),
    make_task("T004", "backend", "backend/main.py", ["T001"]),
    make_task("T005", "tester", "tests/test_main.py", ["T002", "T003", "T004"]),
]


class MockRouter:
    def __init__(self):
        self.lock = threading.Lock()
        self.pair = threading.Barrier(2, timeout=5)
        self.active = self.peak = 0
        self.calls = []

    def invoke(self, role, prompt):
        with self.lock:
            self.calls.append(role)
            self.active += 1
            self.peak = max(self.active, self.peak)
            wait_for_peer = len(self.calls) in (2, 3)
        try:
            # 同步第一对兄弟任务，串行调度时必然失败，不依赖 sleep 的时序。
            if wait_for_peer:
                self.pair.wait()
            task = next(t for t in TASKS if t["role"] == role)
            return json.dumps({
                "summary": "模拟任务完成",
                "files": [{"path": task["deliverables"][0], "content": "# generated\n"}],
            })
        finally:
            with self.lock:
                self.active -= 1


class ParallelWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = TaskStore(self.root)
        for task in TASKS:
            self.store.add_task(task)

    def test_wal_and_atomic_claim(self):
        self.assertEqual(self.store.database_status()["journal_mode"], "wal")
        self.assertFalse(self.store.claim_task("T005"))
        # 这里的线程池只用于同一行的抢占测试，不参与工作流调度。
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = list(pool.map(self.store.claim_task, ["T001"] * 8))
        self.assertEqual(sum(claims), 1)
        self.store.recover_interrupted()
        self.assertEqual(self.store.summary(), {"pending": 5})

    @patch.object(StorageManager, "check_ready", return_value=True)
    @patch("workflows.dev_workflow_v4.DeliveryPipeline")
    def test_bounded_fan_out_join_and_resume(self, pipeline, check_ready):
        router = MockRouter()
        args = (self.root, self.store, {"tasks": TASKS}, "创建测试项目", router)
        self.assertIs(run_workflow(*args, max_workers=2), True)
        self.assertEqual(self.store.summary(), {"completed": 5})
        self.assertEqual(router.peak, 2)
        self.assertEqual(router.calls[0], "designer")
        self.assertEqual(router.calls[-1], "tester")
        self.assertCountEqual(router.calls, [task["role"] for task in TASKS])
        for task in TASKS:
            self.assertTrue((self.root / task["deliverables"][0]).is_file())
        self.assertIs(run_workflow(*args, max_workers=2), True)
        self.assertEqual(len(router.calls), 5)
        self.assertEqual(check_ready.call_count, 5)
        pipeline.assert_not_called()

    def test_duplicate_deliverable_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_tasks([TASKS[0], make_task("OTHER", "designer", "design/ui.md")])


if __name__ == "__main__":
    unittest.main()
