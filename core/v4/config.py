from pathlib import Path

# ==========================
# 项目路径
# ==========================

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = Path("/mnt/e/AI-Agent")

PROJECT_DIR = DATA_DIR / "projects"
ARTIFACT_DIR = DATA_DIR / "artifacts"
BACKUP_DIR = DATA_DIR / "backups"
ARCHIVE_LOG_DIR = DATA_DIR / "logs"
MODEL_DIR = DATA_DIR / "models"
DOWNLOAD_DIR = DATA_DIR / "downloads"

SANDBOX_DIR = BASE_DIR / "workspace" / "sandbox"
LOG_DIR = BASE_DIR / "logs" / "v4"

# ==========================
# 全局资源预算
# ==========================

MAX_WORKERS = 6
MAX_QUEUED_TASKS = 100

TOTAL_CPU_BUDGET = 32
TOTAL_MEMORY_MB = 28 * 1024

MIN_AVAILABLE_MEMORY_MB = 6 * 1024

DEFAULT_CPU = 4
DEFAULT_MEMORY_MB = 4096
DEFAULT_PIDS_LIMIT = 512

MAX_TASK_CPU = 8
MAX_TASK_MEMORY_MB = 8192

DEFAULT_TIMEOUT = 600
HEAVY_TASK_TIMEOUT = 1200

MAX_REPAIR_ATTEMPTS = 3

# ==========================
# 磁盘保护
# ==========================

MIN_D_FREE_GB = 30
MIN_E_FREE_GB = 30

D_DRIVE = Path("/mnt/d")
E_DRIVE = Path("/mnt/e")

# ==========================
# Docker 安全策略
# ==========================

REQUIRE_ROOTLESS = True
ALLOW_PRIVILEGED = False
ALLOW_DOCKER_SOCKET = False
DEFAULT_NETWORK = "none"

READ_ONLY_ROOTFS = True
DROP_ALL_CAPABILITIES = True
NO_NEW_PRIVILEGES = True
DISABLE_CONTAINER_SWAP = True

# ==========================
# Agent 角色资源配置
# ==========================

ROLE_RESOURCES = {
    "designer": {
        "cpu": 2,
        "memory_mb": 2048,
        "pids": 256,
        "timeout": 600,
    },
    "frontend_app": {
        "cpu": 6,
        "memory_mb": 6144,
        "pids": 512,
        "timeout": 1200,
    },
    "frontend_web": {
        "cpu": 4,
        "memory_mb": 4096,
        "pids": 512,
        "timeout": 600,
    },
    "frontend_h5": {
        "cpu": 4,
        "memory_mb": 4096,
        "pids": 512,
        "timeout": 600,
    },
    "frontend_admin": {
        "cpu": 4,
        "memory_mb": 4096,
        "pids": 512,
        "timeout": 600,
    },
    "backend": {
        "cpu": 6,
        "memory_mb": 6144,
        "pids": 512,
        "timeout": 900,
    },
    "tester": {
        "cpu": 4,
        "memory_mb": 4096,
        "pids": 512,
        "timeout": 900,
    },
    "java_build": {
        "cpu": 8,
        "memory_mb": 8192,
        "pids": 1024,
        "timeout": 1200,
    },
}


def get_role_resources(role):
    return dict(
        ROLE_RESOURCES.get(
            role,
            {
                "cpu": DEFAULT_CPU,
                "memory_mb": DEFAULT_MEMORY_MB,
                "pids": DEFAULT_PIDS_LIMIT,
                "timeout": DEFAULT_TIMEOUT,
            },
        )
    )


# W12 unified system configuration
from core.v4.system_config import load_config

_SYSTEM_CONFIG = load_config()

for _key in (
    "MAX_WORKERS",
    "MAX_QUEUED_TASKS",
    "TOTAL_CPU_BUDGET",
    "TOTAL_MEMORY_MB",
    "MIN_AVAILABLE_MEMORY_MB",
    "MAX_TASK_CPU",
    "MAX_TASK_MEMORY_MB",
    "DEFAULT_TIMEOUT",
    "HEAVY_TASK_TIMEOUT",
    "MAX_REPAIR_ATTEMPTS",
    "MIN_D_FREE_GB",
    "MIN_E_FREE_GB",
    "ROLE_RESOURCES",
):
    globals()[_key] = _SYSTEM_CONFIG[_key]
