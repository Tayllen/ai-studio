from core.v4.storage_manager import StorageManager
import threading

from core.v4.sandbox import DockerSandbox
from core.v4.resource_scheduler import ResourceScheduler


# 当前进程内共享同一个资源调度器
SCHEDULER = ResourceScheduler()


class SandboxExecutor:

    def __init__(self, scheduler=None):

        self.scheduler = (
            scheduler
            if scheduler is not None
            else SCHEDULER
        )

        self.sandbox = DockerSandbox()

        self.lock = threading.Lock()
        self.quarantined = {}

    def execute(
        self,
        task_id,
        image,
        command,
        role="backend",
        wait_timeout=300,
        timeout=None,
    ):

        StorageManager().check_ready()

        lease = self.scheduler.acquire(
            task_id=task_id,
            role=role,
            wait_timeout=wait_timeout,
        )

        try:

            result = self.sandbox.run(
                task_id=task_id,
                image=image,
                command=command,
                role=role,
                timeout=(
                    lease.timeout
                    if timeout is None
                    else timeout
                ),
            )

        except BaseException:

            # 无法确定容器是否已成功清理时，
            # 保留资源配额，等待人工检查。
            with self.lock:
                self.quarantined[lease.lease_id] = task_id

            raise

        check = self.sandbox.docker([
            "ps",
            "-aq",
            "--filter",
            f"name=^/{result.container}$",
        ])

        if (
            check.returncode != 0
            or check.stdout.strip()
        ):

            with self.lock:
                self.quarantined[lease.lease_id] = task_id

            raise RuntimeError(
                "无法确认容器已清理，资源暂时保留"
            )

        self.scheduler.release(lease.lease_id)

        return result

    def status(self):

        result = self.scheduler.status()

        with self.lock:
            result["quarantined"] = dict(
                self.quarantined
            )

        return result
