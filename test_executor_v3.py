import json
from tempfile import TemporaryDirectory
from pathlib import Path

from core.v3.task_store import TaskStore

from workflows.dev_workflow_v3 import run_workflow


class MockRouter:

    def __init__(self):
        self.calls = 0
        self.fail = True

    def invoke(self, role, prompt):

        self.calls += 1

        if role == "designer":

            return json.dumps({
                "summary": "设计完成",
                "files": [{
                    "path": "design/ui.md",
                    "content": "极简UI设计规范"
                }]
            })

        if self.fail:

            return json.dumps({
                "summary": "错误交付",
                "files": [{
                    "path": "backend/main.py",
                    "content": "非法交付"
                }]
            })

        return json.dumps({
            "summary": "前端完成",
            "files": [{
                "path": "frontend/web/index.html",
                "content": "<h1>AI Studio V3</h1>"
            }]
        })


with TemporaryDirectory() as path:

    store = TaskStore(path)

    tasks = [
        {
            "id": "T001",
            "role": "designer",
            "title": "UI设计",
            "description": "创建UI规范",
            "dependencies": [],
            "deliverables": ["design/ui.md"]
        },
        {
            "id": "T002",
            "role": "frontend_web",
            "title": "前端开发",
            "description": "创建首页",
            "dependencies": ["T001"],
            "deliverables": [
                "frontend/web/index.html"
            ]
        }
    ]

    for task in tasks:
        store.add_task(task)

    router = MockRouter()

    plan = {
        "project_name": "V3测试",
        "tasks": tasks
    }

    requirement = "创建测试网页"

    result = run_workflow(
        path,
        store,
        plan,
        requirement,
        router=router
    )

    assert not result
    assert router.calls == 2

    assert store.summary() == {
        "completed": 1,
        "failed": 1
    }

    assert not (
        Path(path) / "backend/main.py"
    ).exists()

    print("\n权限隔离与失败记录测试通过")

    store.set_status("T002", "pending")

    router.fail = False

    result = run_workflow(
        path,
        store,
        plan,
        requirement,
        router=router
    )

    assert result
    assert router.calls == 3

    assert store.summary() == {
        "completed": 2
    }

    assert (
        Path(path)
        / "frontend/web/index.html"
    ).is_file()

    print("失败任务独立恢复测试通过")
    print("已完成任务未重复执行")
    print("模型调用次数符合预期")

print("\nV3独立任务执行器测试全部通过")
