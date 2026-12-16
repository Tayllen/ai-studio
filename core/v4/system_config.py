import copy
import json
import os
import tempfile

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]

CONFIG_PATH = ROOT / "config/system_v4.json"

# Per model request, independent of sandbox and build timeouts.
MODEL_CALL_TIMEOUT_SECONDS = 30 * 60


DEFAULTS = {
    "MAX_WORKERS": 6,
    "MAX_QUEUED_TASKS": 100,
    "MAX_QUEUED_JOBS": 20,

    "MODEL_GLOBAL_LIMIT": 3,
    "MODEL_CODEX_LIMIT": 2,
    "MODEL_OPENROUTER_LIMIT": 2,

    "TOTAL_CPU_BUDGET": 32,
    "TOTAL_MEMORY_MB": 28672,
    "MIN_AVAILABLE_MEMORY_MB": 6144,

    "MAX_TASK_CPU": 8,
    "MAX_TASK_MEMORY_MB": 8192,

    "CODEX_PLANNING_TIMEOUT": MODEL_CALL_TIMEOUT_SECONDS,
    "DEFAULT_TIMEOUT": 600,
    "HEAVY_TASK_TIMEOUT": 1200,

    "MAX_REPAIR_ATTEMPTS": 3,

    "MIN_C_FREE_GB": 15,
    "MIN_D_FREE_GB": 30,
    "MIN_E_FREE_GB": 30,

    "ROLE_RESOURCES": {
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
    },
}


LIMITS = {
    "MAX_WORKERS": (1, 10),
    "MAX_QUEUED_TASKS": (10, 500),
    "MAX_QUEUED_JOBS": (1, 100),

    "MODEL_GLOBAL_LIMIT": (1, 8),
    "MODEL_CODEX_LIMIT": (1, 3),
    "MODEL_OPENROUTER_LIMIT": (1, 5),

    "TOTAL_CPU_BUDGET": (4, 36),
    "TOTAL_MEMORY_MB": (4096, 32768),
    "MIN_AVAILABLE_MEMORY_MB": (4096, 12288),

    "MAX_TASK_CPU": (4, 16),
    "MAX_TASK_MEMORY_MB": (4096, 16384),

    "CODEX_PLANNING_TIMEOUT": (60, 3600),
    "DEFAULT_TIMEOUT": (60, 3600),
    "HEAVY_TASK_TIMEOUT": (60, 7200),

    "MAX_REPAIR_ATTEMPTS": (0, 5),

    "MIN_C_FREE_GB": (10, 100),
    "MIN_D_FREE_GB": (15, 200),
    "MIN_E_FREE_GB": (15, 200),
}


def host_resources():

    cpu = len(os.sched_getaffinity(0))

    memory = 0

    with open("/proc/meminfo", encoding="utf-8") as file:

        for line in file:

            if line.startswith("MemTotal:"):

                memory = int(line.split()[1]) // 1024

                break

    if memory <= 0:
        raise RuntimeError("无法读取系统内存")

    return {
        "cpu": cpu,
        "memory_mb": memory,
    }


def validate(data, *, legacy=False):

    if not isinstance(data, dict):
        raise ValueError("配置格式无效")

    # Only upgrade a complete old file/backup, never an incomplete settings POST.
    key = "CODEX_PLANNING_TIMEOUT"
    if legacy and set(data) == set(DEFAULTS) - {key}:
        data = {**data, key: DEFAULTS[key]}

    if set(data) != set(DEFAULTS):
        raise ValueError("配置字段不完整或包含未知字段")

    for key, (minimum, maximum) in LIMITS.items():

        value = data[key]

        if type(value) is not int:

            raise ValueError(f"{key} 必须是整数")

        if not minimum <= value <= maximum:

            raise ValueError(
                f"{key} 必须在 {minimum} 至 {maximum} 之间"
            )

    host = host_resources()

    if data["TOTAL_CPU_BUDGET"] > host["cpu"] - 2:

        raise ValueError("CPU预算过高，必须预留至少2个线程")

    if (
        data["TOTAL_MEMORY_MB"]
        + data["MIN_AVAILABLE_MEMORY_MB"]
        > host["memory_mb"]
    ):

        raise ValueError("内存预算与预留内存之和超过系统内存")

    if data["MAX_TASK_CPU"] > data["TOTAL_CPU_BUDGET"]:

        raise ValueError("单任务CPU超过总预算")

    if data["MAX_TASK_MEMORY_MB"] > data["TOTAL_MEMORY_MB"]:

        raise ValueError("单任务内存超过总预算")

    if data["MODEL_CODEX_LIMIT"] > data["MODEL_GLOBAL_LIMIT"]:

        raise ValueError("Codex并发超过模型总并发")

    if data["MODEL_OPENROUTER_LIMIT"] > data["MODEL_GLOBAL_LIMIT"]:

        raise ValueError("OpenRouter并发超过模型总并发")

    if data["HEAVY_TASK_TIMEOUT"] < data["DEFAULT_TIMEOUT"]:

        raise ValueError("重型任务超时不能小于默认超时")

    roles = data["ROLE_RESOURCES"]

    if not isinstance(roles, dict):

        raise ValueError("角色资源格式无效")

    if set(roles) != set(DEFAULTS["ROLE_RESOURCES"]):

        raise ValueError("角色配置不完整")

    for role, resources in roles.items():

        if not isinstance(resources, dict):

            raise ValueError(f"{role} 配置无效")

        if set(resources) != {
            "cpu", "memory_mb", "pids", "timeout"
        }:

            raise ValueError(f"{role} 配置字段无效")

        for value in resources.values():

            if type(value) is not int:

                raise ValueError(f"{role} 资源必须为整数")

        if not 1 <= resources["cpu"] <= data["MAX_TASK_CPU"]:

            raise ValueError(f"{role} CPU资源超限")

        if not 512 <= resources["memory_mb"] <= data["MAX_TASK_MEMORY_MB"]:

            raise ValueError(f"{role} 内存资源超限")

        if not 64 <= resources["pids"] <= 2048:

            raise ValueError(f"{role} 进程数超限")

        if not 60 <= resources["timeout"] <= data["HEAVY_TASK_TIMEOUT"]:

            raise ValueError(f"{role} 执行超时配置无效")

    return copy.deepcopy(data)


def load_config():

    if not CONFIG_PATH.exists():

        return copy.deepcopy(DEFAULTS)

    if CONFIG_PATH.is_symlink():

        raise PermissionError("禁止使用链接配置文件")

    data = json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )

    return validate(data, legacy=True)


def save_config(data):

    data = validate(data)

    CONFIG_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    fd, name = tempfile.mkstemp(
        prefix=".system-v4-",
        suffix=".tmp",
        dir=CONFIG_PATH.parent,
    )

    try:

        with os.fdopen(
            fd,
            "w",
            encoding="utf-8",
        ) as file:

            json.dump(
                data,
                file,
                ensure_ascii=False,
                indent=2,
            )

            file.write("\n")

            file.flush()

            os.fsync(file.fileno())

        os.replace(name, CONFIG_PATH)

    finally:

        Path(name).unlink(missing_ok=True)

    return data
