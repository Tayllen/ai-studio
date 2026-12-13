import json
import time

from pathlib import Path

from core.v4.config import ARCHIVE_LOG_DIR
from core.v4.sandbox import DockerSandbox
from core.v4.storage_manager import StorageManager
from core.v4.docker_maintenance import DockerMaintenance


class HealthCheck:

    def __init__(self):

        self.storage = StorageManager()

        self.docker = DockerMaintenance()

        self.sandbox = DockerSandbox()

    def run(self):

        errors = []
        warnings = []

        storage = self.storage.report()

        for name, disk in storage["disks"].items():

            status = disk["status"]

            if status == "critical":

                errors.append(
                    f"{name}盘空间不足或未挂载"
                )

            elif status == "warning":

                warnings.append(
                    f"{name}盘剩余空间较低"
                )

        docker_info = {}

        try:

            info = self.sandbox.check_environment()

            docker_info = {
                "status": "healthy",
                "cpu": info.get("NCPU"),
                "memory_bytes": info.get("MemTotal"),
                "cgroup_version": info.get("CgroupVersion"),
                "root_dir": info.get("DockerRootDir"),
            }

        except Exception as e:

            docker_info = {
                "status": "critical",
                "error": str(e),
            }

            errors.append("Docker 环境异常")

        containers = []

        docker_usage = ""

        try:

            containers = self.docker.stopped_sandboxes()

            docker_usage = self.docker.disk_usage()

            if containers:

                warnings.append(
                    "发现未运行的沙箱容器，需要检查"
                )

        except Exception as e:

            errors.append(
                f"Docker维护检查失败: {e}"
            )

        if storage["logs"]["warning"]:

            warnings.append("日志容量超过预警阈值")

        if storage["oversized_logs"]:

            warnings.append("发现超大执行日志")

        if storage["expired_logs"]:

            warnings.append("发现过期执行日志")

        if storage["old_workspaces"]:

            warnings.append("发现较早的临时工作区")

        report = {
            "timestamp": time.strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "status": (
                "critical" if errors
                else "warning" if warnings
                else "healthy"
            ),
            "errors": errors,
            "warnings": warnings,
            "docker": docker_info,
            "storage": storage,
            "docker_disk_usage": docker_usage,
            "stopped_sandboxes": containers,
        }

        return report

    def save(self, report):

        root = Path(
            ARCHIVE_LOG_DIR / "health"
        )

        root.mkdir(
            parents=True,
            exist_ok=True
        )

        target = root / "latest.json"

        temporary = root / "latest.json.tmp"

        temporary.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8"
        )

        temporary.replace(target)

        return target


if __name__ == "__main__":

    health = HealthCheck()

    report = health.run()

    path = health.save(report)

    print(json.dumps(
        report,
        ensure_ascii=False,
        indent=2,
    ))

    print("\n报告位置:", path)
