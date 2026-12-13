import json
import re

from pathlib import Path
from datetime import datetime

from dashboard.backend.settings import (
    DATA_ROOT,
    WORKSPACE_DIR,
)

from dashboard.backend.services.runtime_logs import redact


REPORT_TYPES = {
    "build": ["build", "builds"],
    "tests": ["tests", "test"],
    "quality": ["quality"],
    "repair": ["repair", "repairs"],
    "pipeline": ["pipeline"],
}

MAX_REPORT_BYTES = 20 * 1024**2


def project_root(project_id):

    if not re.fullmatch(
        r"[A-Za-z0-9_-]+",
        project_id,
    ):
        raise ValueError("非法项目编号")

    path = WORKSPACE_DIR / project_id

    if path.is_symlink():
        raise ValueError("非法项目目录")

    root = path.resolve()

    if root.parent != WORKSPACE_DIR.resolve():
        raise ValueError("项目目录越权")

    if not root.is_dir():
        raise FileNotFoundError("项目不存在")

    return root


def safe_data(value, depth=0):

    if depth > 15:
        return "[内容层级过深]"

    if isinstance(value, str):
        return redact(value[:60000])

    if isinstance(value, list):
        return [
            safe_data(item, depth + 1)
            for item in value[:500]
        ]

    if isinstance(value, dict):

        result = {}

        for key, item in value.items():

            name = str(key)

            normalized = name.lower().replace("-", "_")

            if any(secret in normalized for secret in (
                "api_key",
                "access_token",
                "refresh_token",
                "authorization",
                "password",
                "client_secret",
            )):

                result[name] = "[REDACTED]"

            else:

                result[name] = safe_data(
                    item,
                    depth + 1,
                )

        return result

    return value


def read_report(path):

    if path.is_symlink() or not path.is_file():
        return None

    if path.stat().st_size > MAX_REPORT_BYTES:
        return None

    data = json.loads(
        path.read_text(encoding="utf-8")
    )

    return data if isinstance(data, dict) else None


def report_matches(data, root):

    project = data.get("project")

    if not isinstance(project, str):
        return False

    return Path(project).resolve() == root


def report_summary(data, path, kind, folder):

    timestamp = path.stat().st_mtime

    return {
        "id": folder + "/" + path.name,
        "type": kind,
        "name": path.name,
        "status": data.get("status"),
        "success": data.get("success"),
        "total": data.get("total"),
        "passed": data.get("passed"),
        "failed": data.get("failed"),
        "no_tests": data.get("no_tests"),
        "unsupported": data.get("unsupported"),
        "attempts": data.get("attempts"),
        "duration": data.get("duration"),
        "repair_status": data.get("repair_status"),
        "timestamp": timestamp,
        "time": datetime.fromtimestamp(
            timestamp
        ).strftime("%Y-%m-%d %H:%M:%S"),
    }


def list_reports(project_id):

    root = project_root(project_id)

    reports = {
        kind: []
        for kind in REPORT_TYPES
    }

    scanned = 0
    errors = 0
    truncated = False

    for kind, folders in REPORT_TYPES.items():

        for folder in folders:

            directory = DATA_ROOT / "logs" / folder

            if (
                not directory.is_dir()
                or directory.is_symlink()
            ):
                continue

            candidates = []

            for path in directory.glob("*.json"):

                try:
                    if not path.is_symlink():
                        candidates.append((
                            path.stat().st_mtime,
                            path,
                        ))
                except OSError:
                    errors += 1

            if len(candidates) > 300:
                truncated = True

            for _, path in sorted(
                candidates,
                reverse=True,
            )[:300]:

                scanned += 1

                try:

                    data = read_report(path)

                    if data is None:
                        continue

                    if not report_matches(data, root):
                        continue

                    reports[kind].append(
                        report_summary(
                            data,
                            path,
                            kind,
                            folder,
                        )
                    )

                except (OSError, ValueError, TypeError):

                    errors += 1

        reports[kind].sort(
            key=lambda item: item["timestamp"],
            reverse=True,
        )

        reports[kind] = reports[kind][:50]

    latest = {
        kind: rows[0] if rows else None
        for kind, rows in reports.items()
    }

    return {
        "project_id": project_id,
        "latest": latest,
        "reports": reports,
        "scanned": scanned,
        "errors": errors,
        "truncated": truncated,
        "scope": "historical_reports",
    }


def get_report(project_id, kind, report_id):

    root = project_root(project_id)

    if kind not in REPORT_TYPES:
        raise ValueError("非法报告类型")

    parts = report_id.split("/")

    if len(parts) != 2:
        raise ValueError("非法报告编号")

    folder, filename = parts

    if folder not in REPORT_TYPES[kind]:
        raise ValueError("非法报告目录")

    if not re.fullmatch(
        r"[A-Za-z0-9_.-]+\.json",
        filename,
    ):
        raise ValueError("非法报告文件名")

    directory = DATA_ROOT / "logs" / folder

    if directory.is_symlink():
        raise PermissionError("非法报告目录")

    path = directory / filename

    if path.resolve().parent != directory.resolve():
        raise PermissionError("报告路径越权")

    data = read_report(path)

    if data is None:
        raise FileNotFoundError("报告不存在")

    if not report_matches(data, root):
        raise PermissionError("报告不属于当前项目")

    return {
        "summary": report_summary(
            data,
            path,
            kind,
            folder,
        ),
        "report": safe_data(data),
    }
