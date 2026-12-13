import math
import shutil
import threading
import time
import uuid

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, asdict

from core.v4.config import (
    MAX_WORKERS,
    MAX_QUEUED_TASKS,
    TOTAL_CPU_BUDGET,
    TOTAL_MEMORY_MB,
    MIN_AVAILABLE_MEMORY_MB,
    MAX_TASK_CPU,
    MAX_TASK_MEMORY_MB,
    D_DRIVE,
    E_DRIVE,
    MIN_D_FREE_GB,
    MIN_E_FREE_GB,
    get_role_resources,
)


@dataclass(frozen=True)
class ResourceLease:

    lease_id: str
    task_id: str
    role: str
    cpu: int
    memory_mb: int
    pids: int
    timeout: int
    acquired_at: float


class ResourceScheduler:

    def __init__(
        self,
        max_workers=MAX_WORKERS,
        total_cpu=TOTAL_CPU_BUDGET,
        total_memory_mb=TOTAL_MEMORY_MB,
        check_host=True,
    ):

        if min(
            max_workers,
            total_cpu,
            total_memory_mb
        ) <= 0:
            raise ValueError("资源预算必须大于0")

        self.max_workers = max_workers
        self.total_cpu = total_cpu
        self.total_memory_mb = total_memory_mb
        self.check_host = check_host

        self.active = {}
        self.waiting = deque()

        self.condition = threading.Condition(
            threading.RLock()
        )

    def available_memory_mb(self):

        with open(
            "/proc/meminfo",
            encoding="utf-8"
        ) as f:

            for line in f:

                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024

        raise RuntimeError("无法读取可用内存")

    def disk_status(self):

        result = {}

        for name, path, minimum in (
            ("D", D_DRIVE, MIN_D_FREE_GB),
            ("E", E_DRIVE, MIN_E_FREE_GB),
        ):

            mounted = path.is_mount()

            free_gb = (
                shutil.disk_usage(path).free / 1024**3
                if mounted else 0
            )

            result[name] = {
                "mounted": mounted,
                "free_gb": round(free_gb, 2),
                "minimum_gb": minimum,
                "healthy": mounted and free_gb >= minimum,
            }

        return result

    def used_cpu(self):

        with self.condition:

            return sum(
                item.cpu
                for item in self.active.values()
            )

    def used_memory_mb(self):

        with self.condition:

            return sum(
                item.memory_mb
                for item in self.active.values()
            )

    def _can_allocate(self, cpu, memory_mb):

        if len(self.active) >= self.max_workers:
            return False

        if self.used_cpu() + cpu > self.total_cpu:
            return False

        if (
            self.used_memory_mb() + memory_mb
            > self.total_memory_mb
        ):
            return False

        if self.check_host:

            if self.available_memory_mb() < (
                memory_mb + MIN_AVAILABLE_MEMORY_MB
            ):
                return False

            disks = self.disk_status()

            if not all(
                disk["healthy"]
                for disk in disks.values()
            ):
                return False

        return True

    def acquire(
        self,
        task_id,
        role="backend",
        wait_timeout=300,
    ):

        if (
            not isinstance(task_id, str)
            or not task_id.strip()
        ):
            raise ValueError("任务编号不能为空")

        if (
            not math.isfinite(wait_timeout)
            or wait_timeout < 0
        ):
            raise ValueError("等待时间无效")

        resources = get_role_resources(role)

        cpu = resources["cpu"]
        memory = resources["memory_mb"]

        if not 0 < cpu <= min(
            MAX_TASK_CPU, self.total_cpu
        ):
            raise ValueError("任务CPU资源超出预算")

        if not 0 < memory <= min(
            MAX_TASK_MEMORY_MB,
            self.total_memory_mb
        ):
            raise ValueError("任务内存资源超出预算")

        deadline = time.monotonic() + wait_timeout
        ticket = uuid.uuid4().hex

        with self.condition:

            if any(
                item.task_id == task_id
                for item in self.active.values()
            ):
                raise RuntimeError("任务已获得资源")

            if any(
                item["task_id"] == task_id
                for item in self.waiting
            ):
                raise RuntimeError("任务已在等待队列")

            if len(self.waiting) >= MAX_QUEUED_TASKS:
                raise RuntimeError("资源等待队列已满")

            entry = {
                "ticket": ticket,
                "task_id": task_id,
                "role": role,
            }

            self.waiting.append(entry)

            try:

                while True:

                    first = (
                        self.waiting
                        and self.waiting[0]["ticket"] == ticket
                    )

                    if first and self._can_allocate(
                        cpu, memory
                    ):

                        lease = ResourceLease(
                            lease_id=ticket,
                            task_id=task_id,
                            role=role,
                            cpu=cpu,
                            memory_mb=memory,
                            pids=resources["pids"],
                            timeout=resources["timeout"],
                            acquired_at=time.time(),
                        )

                        self.active[ticket] = lease

                        return lease

                    remaining = (
                        deadline - time.monotonic()
                    )

                    if remaining <= 0:
                        raise TimeoutError(
                            f"等待资源超时: {task_id}"
                        )

                    self.condition.wait(
                        timeout=min(remaining, 2)
                    )

            finally:

                self.waiting.remove(entry)
                self.condition.notify_all()

    def release(self, lease_id):

        with self.condition:

            lease = self.active.pop(
                lease_id,
                None
            )

            self.condition.notify_all()

            return lease is not None

    @contextmanager
    def reserve(
        self,
        task_id,
        role="backend",
        wait_timeout=300,
    ):

        lease = self.acquire(
            task_id,
            role,
            wait_timeout
        )

        try:

            yield lease

        finally:

            self.release(lease.lease_id)

    def status(self):

        with self.condition:

            cpu = self.used_cpu()
            memory = self.used_memory_mb()

            return {
                "workers": {
                    "active": len(self.active),
                    "maximum": self.max_workers,
                    "waiting": len(self.waiting),
                },
                "cpu": {
                    "used": cpu,
                    "total": self.total_cpu,
                    "available": self.total_cpu - cpu,
                },
                "memory_mb": {
                    "used": memory,
                    "total": self.total_memory_mb,
                    "available": self.total_memory_mb - memory,
                    "host_available": self.available_memory_mb(),
                },
                "disks": self.disk_status(),
                "active_tasks": [
                    asdict(item)
                    for item in self.active.values()
                ],
                "waiting_tasks": list(self.waiting),
            }
