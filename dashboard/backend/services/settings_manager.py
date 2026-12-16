import hashlib
import json
import subprocess
import uuid

from datetime import datetime
from pathlib import Path

from core.v4.system_config import (
    CONFIG_PATH,
    DEFAULTS,
    LIMITS,
    load_config,
    save_config,
    validate,
    host_resources,
)

from dashboard.backend.services.model_manager import (
    configuration_lock,
)

from dashboard.backend.settings import ROOT, DATA_ROOT


BACKUPS = ROOT / "dashboard/runtime/settings-backups"

SERVICES = {
    "worker": "ai-studio-worker.service",
    "dashboard": "ai-studio-dashboard.service",
    "openclaw": "openclaw-gateway.service",
    "docker": "docker.service",
}


def revision(data):

    payload = json.dumps(
        data,
        sort_keys=True,
        ensure_ascii=False,
    )

    return hashlib.sha256(
        payload.encode()
    ).hexdigest()


def service_status():

    result = []

    for key, unit in SERVICES.items():

        try:

            output = subprocess.run(
                [
                    "systemctl",
                    "--user",
                    "is-active",
                    unit,
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )

            state = output.stdout.strip() or "unknown"

        except (OSError, subprocess.TimeoutExpired):

            state = "unknown"

        result.append({
            "id": key,
            "unit": unit,
            "status": state,
        })

    return result


def backup_settings():

    BACKUPS.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700,
    )

    backup_id = (
        datetime.now().strftime("%Y%m%d-%H%M%S")
        + "-"
        + uuid.uuid4().hex[:8]
    )

    path = BACKUPS / f"{backup_id}.json"

    with path.open("x", encoding="utf-8") as file:

        json.dump(
            load_config(),
            file,
            ensure_ascii=False,
            indent=2,
        )

    path.chmod(0o600)

    return backup_id


def list_backups():

    if not BACKUPS.exists():

        return []

    return [
        {
            "id": path.stem,
            "created_at": datetime.fromtimestamp(
                path.stat().st_mtime
            ).isoformat(),
        }

        for path in sorted(
            BACKUPS.glob("*.json"),
            reverse=True,
        )[:100]

        if path.is_file() and not path.is_symlink()
    ]


def overview():

    data = load_config()

    return {
        "config": data,
        "revision": revision(data),
        "defaults": DEFAULTS,
        "limits": LIMITS,
        "host": host_resources(),
        "services": service_status(),
        "backups": list_backups(),
        "paths": {
            "config": str(CONFIG_PATH),
            "workspace": str(ROOT / "workspace"),
            "data": str(DATA_ROOT),
            "logs": str(DATA_ROOT / "logs"),
            "models": str(DATA_ROOT / "models"),
            "artifacts": str(DATA_ROOT / "artifacts"),
        },
    }


def update_settings(data, expected_revision):

    validate(data)

    with configuration_lock():

        current = load_config()

        if revision(current) != expected_revision:

            raise RuntimeError(
                "配置已经发生变化，请刷新后重新修改"
            )

        backup_id = backup_settings()

        save_config(data)

    return {
        "success": True,
        "backup_id": backup_id,
        "restart_required": any(current[k] != value for k, value in data.items()
                                if k not in {"MODEL_GLOBAL_LIMIT", "MODEL_CODEX_LIMIT",
                                             "MODEL_OPENROUTER_LIMIT", "CODEX_PLANNING_TIMEOUT"}),
    }


def restore_settings(backup_id, expected_revision):

    import re

    if not re.fullmatch(
        r"[0-9]{8}-[0-9]{6}-[a-f0-9]{8}",
        backup_id,
    ):

        raise ValueError("非法备份编号")

    path = BACKUPS / f"{backup_id}.json"

    if path.is_symlink() or not path.is_file():

        raise FileNotFoundError("备份不存在")

    data = json.loads(
        path.read_text(encoding="utf-8")
    )

    return update_settings(
        validate(data, legacy=True),
        expected_revision,
    )
