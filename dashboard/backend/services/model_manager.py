import json
import os
import re
import subprocess
import tempfile
import uuid
import fcntl

from datetime import datetime
from pathlib import Path
from contextlib import contextmanager

from dashboard.backend.settings import (
    ROOT,
    MODEL_CONFIG,
    DASHBOARD_ROOT,
)

from dashboard.backend.services.job_store import JobStore

from dashboard.backend.services.agents import ROLES


BACKUP_DIR = (
    DASHBOARD_ROOT / "runtime/model-backups"
)

NODE_BIN = (
    Path.home()
    / ".nvm/versions/node/v26.12.1/bin"
)

BUSINESS_HOME = (
    Path.home() / ".codex-business"
)

GLOBAL_LOCK = ROOT / "workspace/.v4-global.lock"

ACTIVE_STATES = {
    "queued",
    "planning",
    "design_queued",
    "designing",
    "awaiting_design",
    "awaiting_approval",
    "awaiting_start",
    "approved",
    "developing",
    "pause_requested",
    "cancel_requested",
    "paused",
    "stage_waiting",
    "quota_waiting",
    "rate_waiting",
    "verifying",
    "building",
    "testing",
    "repairing",
    "delivering",
}

SUPPORTED_PROVIDERS = {
    "codex",
    "openrouter",
}


def read_config():

    if MODEL_CONFIG.is_symlink():
        raise PermissionError("禁止使用链接配置文件")

    data = json.loads(
        MODEL_CONFIG.read_text(
            encoding="utf-8"
        )
    )

    if not isinstance(data, dict):
        raise ValueError("模型配置格式无效")

    return data


def public_config():

    config = read_config()

    result = []

    for role, name in ROLES.items():

        item = config.get(role, {})

        if not isinstance(item, dict):
            item = {}

        result.append({
            "role": role,
            "name": name,
            "provider": item.get("provider"),
            "model": item.get("model"),
        })

    return result


@contextmanager
def configuration_lock():

    GLOBAL_LOCK.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with GLOBAL_LOCK.open("a+") as lock:

        try:

            fcntl.flock(
                lock.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )

        except BlockingIOError:

            raise RuntimeError(
                "当前有开发任务正在执行，禁止切换模型"
            )

        with JobStore().connect() as conn:

            placeholders = ",".join(
                "?" for _ in ACTIVE_STATES
            )

            count = conn.execute(
                f"""
                SELECT COUNT(*) FROM jobs
                WHERE status IN ({placeholders})
                """,
                tuple(ACTIVE_STATES),
            ).fetchone()[0]

            if count:

                raise RuntimeError(
                    "存在未结束的开发任务，请完成或取消后再修改模型"
                )

        yield


def business_catalog():
    """Read only non-secret fields from the same CLI inventory as CodexProvider."""
    path = BUSINESS_HOME / 'models_cache.json'
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 24 * 1024 ** 2:
            return []
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or not isinstance(data.get('models'), list):
            return []
        found = {}
        for item in data['models']:
            if not isinstance(item, dict) or item.get('visibility') != 'list' or item.get('supported_in_api') is False:
                continue
            model = item.get('slug')
            if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,119}', model):
                continue
            order = item.get('priority')
            found[model] = order if type(order) is int else 999999
        return sorted(found, key=lambda name: (found[name], name))
    except (OSError, ValueError, RecursionError):
        return []


def validate_model(provider, model):

    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError("当前供应商尚未接入")

    if not isinstance(model, str):
        raise ValueError("模型名称无效")

    model = model.strip()

    if not re.fullmatch(
        r"[A-Za-z0-9._:/-]{1,200}",
        model,
    ):
        raise ValueError("模型名称包含非法字符")

    if provider == 'codex' and re.search(r'(?i)(?:^|/)gpt-6[.]3(?:$|[-.])', model):
        if model not in business_catalog():
            raise ValueError('当前 Codex Business 模型目录未列出该 6.3 型号，未更改配置')

    if provider == "openrouter":

        if not (
            model == "openrouter/free"
            or model.endswith(":free")
        ):

            raise ValueError(
                "当前仅允许OpenRouter免费模型"
            )

    return model


def backup_config(config):

    BACKUP_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    backup_id = (
        datetime.now().strftime(
            "%Y%m%d-%H%M%S"
        )
        + "-"
        + uuid.uuid4().hex[:8]
    )

    path = BACKUP_DIR / (
        backup_id + ".json"
    )

    fd = os.open(
        path,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL,
        0o600,
    )

    with os.fdopen(
        fd,
        "w",
        encoding="utf-8",
    ) as file:

        json.dump(
            config,
            file,
            ensure_ascii=False,
            indent=2,
        )

    return backup_id


def write_config(config):

    fd, filename = tempfile.mkstemp(
        prefix=".models-",
        suffix=".tmp",
        dir=MODEL_CONFIG.parent,
    )

    try:

        with os.fdopen(
            fd,
            "w",
            encoding="utf-8",
        ) as file:

            json.dump(
                config,
                file,
                ensure_ascii=False,
                indent=2,
            )

            file.write("\n")
            file.flush()
            os.fsync(file.fileno())

        os.replace(
            filename,
            MODEL_CONFIG,
        )

    finally:

        Path(filename).unlink(
            missing_ok=True
        )


def update_models(updates):

    if not updates:
        raise ValueError("没有模型修改内容")

    seen = set()

    for item in updates:

        role = item["role"]

        if role not in ROLES:
            raise ValueError("非法Agent角色")

        if role in seen:
            raise ValueError("Agent重复配置")

        seen.add(role)

        item["model"] = validate_model(
            item["provider"],
            item["model"],
        )

    with configuration_lock():

        config = read_config()

        backup_id = backup_config(config)

        for item in updates:

            role = item["role"]

            previous = config.get(role, {})

            if not isinstance(previous, dict):
                previous = {}

            config[role] = {
                **previous,
                "provider": item["provider"],
                "model": item["model"],
            }

        write_config(config)

    return {
        "success": True,
        "backup_id": backup_id,
        "agents": public_config(),
    }


def list_backups():

    if not BACKUP_DIR.is_dir():
        return []

    records = []

    for path in sorted(
        BACKUP_DIR.glob("*.json"),
        reverse=True,
    )[:100]:

        if path.is_symlink():
            continue

        records.append({
            "id": path.stem,
            "bytes": path.stat().st_size,
            "created_at": datetime.fromtimestamp(
                path.stat().st_mtime
            ).isoformat(),
        })

    return records


def restore_backup(backup_id):

    if not re.fullmatch(
        r"[0-9]{8}-[0-9]{6}-[a-f0-9]{8}",
        backup_id,
    ):
        raise ValueError("非法备份编号")

    path = BACKUP_DIR / (
        backup_id + ".json"
    )

    if (
        path.is_symlink()
        or not path.is_file()
    ):
        raise FileNotFoundError("备份不存在")

    data = json.loads(
        path.read_text(encoding="utf-8")
    )

    if not isinstance(data, dict):
        raise ValueError("备份格式无效")

    with configuration_lock():

        current = read_config()

        new_backup = backup_config(current)

        write_config(data)

    return {
        "success": True,
        "backup_id": new_backup,
        "agents": public_config(),
    }


def command(args, env=None):

    try:

        result = subprocess.run(
            args,
            env=env,
            capture_output=True,
            text=True,
            timeout=12,
        )

        return {
            "success": result.returncode == 0,
            "output": result.stdout.strip(),
            "error": result.stderr.strip(),
        }

    except (
        OSError,
        subprocess.TimeoutExpired,
    ):

        return {
            "success": False,
            "output": "",
            "error": "",
        }


def provider_status():

    env = {
        **os.environ,
        "CODEX_HOME": str(BUSINESS_HOME),
        "PATH": str(NODE_BIN) + ":"
                + os.environ.get("PATH", ""),
    }

    env.pop("OPENAI_API_KEY", None)

    codex = command(
        [
            str(NODE_BIN / "codex"),
            "login",
            "status",
        ],
        env=env,
    )

    logged_in = (
        codex["success"]
        and "logged in" in (
            codex["output"]
            + codex["error"]
        ).lower()
        and "not logged in" not in (
            codex["output"]
            + codex["error"]
        ).lower()
    )

    gateway = command([
        "systemctl",
        "--user",
        "is-active",
        "openclaw-gateway.service",
    ])

    return [
        {
            "id": "codex",
            "name": "GPT Business",
            "configured": BUSINESS_HOME.is_dir(),
            "authenticated": logged_in,
            "account_scope": "独立Codex认证目录",
            "available_for_routing": True,
        },
        {
            "id": "openrouter",
            "name": "OpenRouter Free",
            "configured": any(
                item["provider"] == "openrouter"
                for item in public_config()
            ),
            "authenticated": None,
            "account_scope": "现有API认证",
            "available_for_routing": True,
        },
        {
            "id": "openclaw-plus",
            "name": "个人 ChatGPT Plus",
            "configured": gateway["success"],
            "authenticated": None,
            "account_scope": "OpenClaw独立认证",
            "available_for_routing": False,
        },
        {
            "id": "lmstudio",
            "name": "LM Studio",
            "configured": False,
            "authenticated": None,
            "account_scope": "本地模型",
            "available_for_routing": False,
        },
    ]
