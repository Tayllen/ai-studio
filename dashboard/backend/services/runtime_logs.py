import json
import re
import subprocess

from datetime import datetime


ALLOWED_SERVICES = {
    "worker": "ai-studio-worker.service",
    "dashboard": "ai-studio-dashboard.service",
    "openclaw": "openclaw-gateway.service",
    "docker": "docker.service",
}

SECRET_PATTERN = re.compile(
    r'(?i)(authorization|api[_-]?key|access[_-]?token|'
    r'refresh[_-]?token|password|client[_-]?secret)'
    r'\s*[:=]\s*["\']?[^\s,"\'}]+'
)

TOKEN_PATTERN = re.compile(
    r'(?:sk-[A-Za-z0-9_-]{12,}|'
    r'eyJ[A-Za-z0-9_.-]{20,})'
)


def redact(message):

    message = SECRET_PATTERN.sub(
        lambda match: match.group(1) + "=[REDACTED]",
        message,
    )

    return TOKEN_PATTERN.sub(
        "[REDACTED]",
        message,
    )


def classify(message):

    lower = message.lower()

    if any(x in lower for x in (
        "failed",
        "error",
        "失败",
        "异常",
        "traceback",
    )):
        return "error"

    if any(x in lower for x in (
        "warning",
        "警告",
        "阻塞",
    )):
        return "warning"

    if any(x in message for x in (
        "GPT Business",
        "OpenRouter",
        "[Token]",
        "[模型路由]",
    )):
        return "model"

    if any(x in message for x in (
        "[构建",
        "[测试",
        "质量验收",
        "自动修复",
    )):
        return "quality"

    if "[Manager]" in message:
        return "manager"

    if "[Worker]" in message:
        return "worker"

    return "info"


def read_logs(service="worker", limit=300):

    if service not in ALLOWED_SERVICES:

        raise ValueError("非法日志服务")

    limit = max(1, min(int(limit), 2000))

    result = subprocess.run(
        [
            "journalctl",
            "--user",
            "-u",
            ALLOWED_SERVICES[service],
            "-n",
            str(limit),
            "-o",
            "json",
            "--no-pager",
            "--quiet",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )

    if result.returncode != 0:

        raise RuntimeError("无法读取服务日志")

    logs = []

    for line in result.stdout.splitlines():

        try:

            row = json.loads(line)

            timestamp = int(
                row.get("__REALTIME_TIMESTAMP", 0)
            ) / 1000000

            message = row.get("MESSAGE", "")

            if not isinstance(message, str):
                continue

            message = redact(message)

            logs.append({
                "id": row.get("__CURSOR"),
                "timestamp": timestamp,
                "time": datetime.fromtimestamp(
                    timestamp
                ).strftime("%Y-%m-%d %H:%M:%S"),
                "service": service,
                "level": classify(message),
                "message": message[:12000],
            })

        except (
            ValueError,
            TypeError,
            OverflowError,
            OSError,
        ):

            continue

    return logs
