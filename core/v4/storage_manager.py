import json
import shutil
import time

from pathlib import Path

from core.v4.config import (
    SANDBOX_DIR,
    ARCHIVE_LOG_DIR,
    D_DRIVE,
    E_DRIVE,
    MIN_D_FREE_GB,
    MIN_E_FREE_GB,
)


GIB = 1024 ** 3

C_DRIVE = Path("/mnt/c")

WARNING_FREE_GB = 50
from core.v4.system_config import load_config

MIN_C_FREE_GB = load_config()["MIN_C_FREE_GB"]

LOG_WARNING_BYTES = 2 * GIB
MAX_LOG_BYTES = 10 * 1024 * 1024
LOG_RETENTION_DAYS = 30
SANDBOX_RETENTION_DAYS = 7


class StorageManager:

    def disk_status(self):

        result = {}

        for name, path, minimum in (
            ("C", C_DRIVE, MIN_C_FREE_GB),
            ("D", D_DRIVE, MIN_D_FREE_GB),
            ("E", E_DRIVE, MIN_E_FREE_GB),
        ):

            if not path.is_mount():

                result[name] = {
                    "mounted": False,
                    "status": "critical",
                }

                continue

            usage = shutil.disk_usage(path)

            free = usage.free / GIB

            if free < minimum:
                status = "critical"

            elif free < WARNING_FREE_GB:
                status = "warning"

            else:
                status = "healthy"

            result[name] = {
                "mounted": True,
                "total_gb": round(usage.total / GIB, 2),
                "used_gb": round(usage.used / GIB, 2),
                "free_gb": round(free, 2),
                "minimum_gb": minimum,
                "status": status,
            }

        return result

    def directory_size(self, path):

        path = Path(path)

        if not path.exists():
            return 0

        total = 0

        for item in path.rglob("*"):

            try:

                if item.is_symlink():
                    continue

                if item.is_file():
                    total += item.stat().st_size

            except FileNotFoundError:
                continue

        return total

    def check_ready(self):

        disks = self.disk_status()

        errors = []

        for name in ("C", "D", "E"):

            if disks[name]["status"] == "critical":

                errors.append(
                    f"{name}盘空间不足或未挂载"
                )

        if errors:
            raise RuntimeError("; ".join(errors))

        return True

    def expired_logs(self):

        root = (
            ARCHIVE_LOG_DIR / "sandbox"
        ).resolve()

        if not root.exists():
            return []

        cutoff = (
            time.time()
            - LOG_RETENTION_DAYS * 86400
        )

        candidates = []

        for item in root.glob("*.json"):

            if item.is_symlink():
                continue

            if not item.is_file():
                continue

            try:

                if item.stat().st_mtime < cutoff:

                    candidates.append({
                        "path": str(item),
                        "bytes": item.stat().st_size,
                    })

            except FileNotFoundError:
                continue

        return candidates

    def oversized_logs(self):

        root = (
            ARCHIVE_LOG_DIR / "sandbox"
        ).resolve()

        result = []

        if not root.exists():
            return result

        for item in root.glob("*.json"):

            if item.is_symlink():
                continue

            try:

                if (
                    item.is_file()
                    and item.stat().st_size
                    > MAX_LOG_BYTES
                ):

                    result.append({
                        "path": str(item),
                        "bytes": item.stat().st_size,
                    })

            except FileNotFoundError:
                continue

        return result

    def old_workspaces(self):

        root = SANDBOX_DIR.resolve()

        if not root.exists():
            return []

        cutoff = (
            time.time()
            - SANDBOX_RETENTION_DAYS * 86400
        )

        candidates = []

        for item in root.iterdir():

            if item.is_symlink():
                continue

            if not item.is_dir():
                continue

            try:

                if item.stat().st_mtime < cutoff:

                    candidates.append({
                        "path": str(item),
                        "bytes": self.directory_size(item),
                    })

            except FileNotFoundError:
                continue

        return candidates

    def report(self):

        log_bytes = self.directory_size(
            ARCHIVE_LOG_DIR / "sandbox"
        )

        workspace_bytes = self.directory_size(
            SANDBOX_DIR
        )

        return {
            "disks": self.disk_status(),

            "sandbox": {
                "path": str(SANDBOX_DIR),
                "size_mb": round(
                    workspace_bytes / 1024**2, 2
                ),
            },

            "logs": {
                "path": str(ARCHIVE_LOG_DIR),
                "size_mb": round(
                    log_bytes / 1024**2, 2
                ),
                "warning": (
                    log_bytes > LOG_WARNING_BYTES
                ),
            },

            "expired_logs": self.expired_logs(),

            "oversized_logs": self.oversized_logs(),

            "old_workspaces": self.old_workspaces(),
        }


if __name__ == "__main__":

    manager = StorageManager()

    print(json.dumps(
        manager.report(),
        ensure_ascii=False,
        indent=2,
    ))
