import json

from concurrent.futures import ThreadPoolExecutor

from core.v4.sandbox_executor import SandboxExecutor


executor = SandboxExecutor()


def worker(index):

    result = executor.execute(
        task_id=f"parallel_test_{index}",
        image="alpine:latest",
        command=[
            "sh",
            "-c",
            "sleep 3; echo TASK_COMPLETED"
        ],
        role="frontend_web",
    )

    print(
        f"任务{index}: "
        f"成功={result.success}, "
        f"耗时={result.duration}s"
    )

    assert result.success

    return result


print("===== 初始资源状态 =====")

print(json.dumps(
    executor.status(),
    ensure_ascii=False,
    indent=2,
))

with ThreadPoolExecutor(max_workers=6) as pool:

    results = list(
        pool.map(worker, range(6))
    )

assert len(results) == 6
assert all(item.success for item in results)

status = executor.status()

assert status["workers"]["active"] == 0
assert status["workers"]["waiting"] == 0
assert status["cpu"]["used"] == 0
assert status["memory_mb"]["used"] == 0
assert not status["quarantined"]

print("\n===== 最终资源状态 =====")

print(json.dumps(
    status,
    ensure_ascii=False,
    indent=2,
))

print("\nALL PARALLEL SANDBOX TESTS PASSED")
