from pathlib import Path
from tempfile import TemporaryDirectory

from dashboard.backend.services.job_store import JobStore


with TemporaryDirectory() as directory:

    store = JobStore(
        Path(directory) / "test.db"
    )

    first = store.submit(
        "Python计算器",
        "开发计算器并编写单元测试",
    )

    assert first["status"] == "queued"

    print("[PASS] 创建项目")

    claimed = store.claim_next()

    assert claimed["id"] == first["id"]
    assert claimed["status"] == "planning"

    print("[PASS] 自动领取任务")

    second = store.submit(
        "Go测试项目",
        "开发Go工具",
    )

    assert store.claim_next() is None

    print("[PASS] 单项目执行限制")

    store.save_plan(
        first["id"],
        {"tasks": []},
    )

    assert (
        store.get(first["id"])["status"]
        == "awaiting_approval"
    )

    print("[PASS] 开发方案保存")

    assert store.approve(first["id"])

    assert not store.approve(first["id"])
    assert store.get(first["id"])["status"] == "awaiting_start"
    assert store.start(first["id"], store.get(first["id"])["updated_at"])

    print("[PASS] 审批及重复审批保护")

    claimed = store.claim_next()

    assert claimed["status"] == "developing"

    assert store.pause(first["id"])
    assert store.claim_next() is None
    assert store.set_stage(first["id"], "testing") == "pause"
    store.finish(first["id"], success=False)
    assert store.get(first["id"])["status"] == "paused"
    assert store.resume(first["id"])
    assert store.get(first["id"])["status"] == "awaiting_start"
    assert store.start(first["id"], store.get(first["id"])["updated_at"])
    assert store.claim_next()["id"] == first["id"]
    store.set_stage(first["id"], "delivering")
    assert not store.cancel(first["id"])
    assert not store.pause(first["id"])

    print("[PASS] 运行中暂停、恢复及交付提交保护")

    assert store.recover_interrupted() == 1

    assert (
        store.get(first["id"])["status"]
        == "interrupted"
    )

    print("[PASS] 中断任务识别")

    assert store.cancel(second["id"])

    print("[PASS] 等待任务取消")

    reopened = JobStore(
        Path(directory) / "test.db"
    )

    assert len(reopened.list()) == 2

    print("[PASS] SQLite持久化")

print("\nALL JOB STORE TESTS PASSED")
