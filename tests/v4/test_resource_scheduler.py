import threading
import time

from concurrent.futures import ThreadPoolExecutor

from core.v4.resource_scheduler import ResourceScheduler


scheduler = ResourceScheduler(
    max_workers=2,
    total_cpu=12,
    total_memory_mb=12288,
    check_host=False,
)


# 1. 资源申请和释放

with scheduler.reserve("task1", "backend"):

    assert scheduler.used_cpu() == 6
    assert scheduler.used_memory_mb() == 6144

assert scheduler.used_cpu() == 0
assert scheduler.used_memory_mb() == 0

print("[PASS] 资源申请和释放")


# 2. 资源预算限制

a = scheduler.acquire("task2", "backend")
b = scheduler.acquire("task3", "backend")

try:

    scheduler.acquire(
        "task4",
        "backend",
        wait_timeout=1,
    )

except TimeoutError:

    print("[PASS] CPU及内存预算限制")

else:

    raise AssertionError("资源限制未生效")

finally:

    scheduler.release(a.lease_id)
    scheduler.release(b.lease_id)


# 3. 异常后自动释放

try:

    with scheduler.reserve("error_task", "backend"):
        raise RuntimeError("测试异常")

except RuntimeError:

    pass

assert scheduler.used_cpu() == 0
assert scheduler.used_memory_mb() == 0

print("[PASS] 异常后资源释放")


# 4. 禁止重复申请

with scheduler.reserve("duplicate", "backend"):

    try:

        scheduler.acquire("duplicate", "backend")

    except RuntimeError:

        print("[PASS] 禁止重复申请资源")

    else:

        raise AssertionError("重复任务检查失败")


# 5. 多线程并行测试

running = 0
peak = 0
lock = threading.Lock()
barrier = threading.Barrier(2)


def worker(index):

    global running, peak

    with scheduler.reserve(
        f"parallel_{index}",
        "backend",
        wait_timeout=20,
    ):

        with lock:

            running += 1
            peak = max(peak, running)

        try:

            barrier.wait(timeout=10)
            time.sleep(0.3)

        finally:

            with lock:
                running -= 1


with ThreadPoolExecutor(max_workers=6) as pool:

    list(pool.map(worker, range(6)))


assert peak == 2
assert scheduler.used_cpu() == 0
assert scheduler.used_memory_mb() == 0
assert not scheduler.active
assert not scheduler.waiting

print("[PASS] 多线程并发限制")
print("[PASS] 所有资源已释放")
print("峰值并发:", peak)

print("\nALL RESOURCE SCHEDULER TESTS PASSED")
