from tempfile import TemporaryDirectory

from core.v3.task_store import TaskStore

from core.v3.validator import (
    snapshot,
    compare_changes,
    write_if_changed,
    validate_deliverables
)

with TemporaryDirectory() as path:

    store = TaskStore(path)

    store.add_task({
        "id": "T001",
        "role": "designer",
        "title": "UI设计",
        "description": "创建设计规范",
        "dependencies": [],
        "deliverables": ["design/ui.md"]
    })

    store.add_task({
        "id": "T002",
        "role": "frontend_app",
        "title": "App开发",
        "description": "创建入口文件",
        "dependencies": ["T001"],
        "deliverables": [
            "frontend/app/lib/main.dart"
        ]
    })

    ready = store.get_ready_tasks()

    assert len(ready) == 1
    assert ready[0]["id"] == "T001"

    print("任务依赖检查通过")

    assert store.claim_task("T001")

    files = ["design/ui.md"]

    before = snapshot(path, files)

    assert write_if_changed(
        path, files[0], "UI Design V1"
    ) == "written"

    assert write_if_changed(
        path, files[0], "UI Design V1"
    ) == "unchanged"

    print("文件幂等写入测试通过")

    after = snapshot(path, files)

    assert compare_changes(
        before, after
    ) == files

    print("文件变更检测通过")

    passed, errors = validate_deliverables(
        path, files
    )

    assert passed

    store.set_status("T001", "completed")

    print("交付物检查通过")

    store = TaskStore(path)

    ready = store.get_ready_tasks()

    assert len(ready) == 1
    assert ready[0]["id"] == "T002"

    print("SQLite持久化测试通过")

    assert store.claim_task("T002")

    store.recover_interrupted()

    assert store.get_ready_tasks()[0]["id"] == "T002"

    print("中断恢复测试通过")

    print("任务状态:", store.summary())

print("V3核心任务基础测试全部通过")
