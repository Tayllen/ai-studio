import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from core.v4.run_control import snapshot
from dashboard.backend.services.job_store import DB_PATH

from dashboard.backend.settings import (
    WORKSPACE_DIR,
    ARTIFACT_DIR,
    DATA_ROOT,
)

from dashboard.backend.services.projects import (
    project_detail,
)


def latest_report(folder, project_root):

    directory = DATA_ROOT / "logs" / folder

    if not directory.is_dir():
        return None

    candidates = []

    for path in directory.glob("*.json"):

        try:
            if path.is_symlink():
                continue

            if path.stat().st_size > 20 * 1024**2:
                continue

            candidates.append(
                (path.stat().st_mtime, path)
            )

        except OSError:
            continue

    for _, path in sorted(
        candidates,
        reverse=True,
    )[:200]:

        try:

            data = json.loads(
                path.read_text(encoding="utf-8")
            )

            project = data.get("project")

            if not project:
                continue

            if Path(project).resolve() != project_root:
                continue

            return {
                "status": data.get("status"),
                "success": data.get("success"),
                "total": data.get("total"),
                "passed": data.get("passed"),
                "failed": data.get("failed"),
                "unsupported": data.get("unsupported"),
                "no_tests": data.get("no_tests"),
                "duration": data.get("duration"),
                "repair_status": data.get("repair_status"),
                "updated_at": path.stat().st_mtime,
                "report_name": path.name,
            }

        except (OSError, ValueError, TypeError):
            continue

    return None


def delivery_records(project_id):

    root = ARTIFACT_DIR / project_id

    if not root.is_dir() or root.is_symlink():
        return []

    records = []

    for path in sorted(root.iterdir(), reverse=True):

        if path.is_symlink() or not path.is_dir():
            continue

        if not path.name.startswith("release_"):
            continue

        manifest = path / "manifest.json"

        if not manifest.is_file() or manifest.is_symlink():
            continue

        try:

            if manifest.stat().st_size > 10 * 1024**2:
                continue

            data = json.loads(
                manifest.read_text(encoding="utf-8")
            )

            records.append({
                "release_id": path.name,
                "created_at": data.get("created_at"),
                "total_files": data.get("total_files"),
                "total_bytes": data.get("total_bytes"),
                "path": str(path),
            })

        except (OSError, ValueError):
            continue

    return records


def live_workflow(root):
    data = snapshot(root)
    # A paused job can be cancelled or requeued while there is no Worker in the graph.
    if data and data['owner'] == 'worker' and DB_PATH.is_file() and not DB_PATH.is_symlink():
        with closing(sqlite3.connect(DB_PATH.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
            row = db.execute('SELECT status FROM jobs WHERE id=? AND project_id=?',
                             (root.name, root.name)).fetchone()
            if row:
                data['job_status'] = row[0]
    return data


def project_lifecycle(project_id):

    if not re.fullmatch(
        r"[A-Za-z0-9_-]+",
        project_id,
    ):
        raise ValueError("非法项目编号")

    detail = project_detail(project_id)

    root = (WORKSPACE_DIR / project_id).resolve()

    tasks = detail["tasks"]

    completed = sum(
        task["status"] == "completed"
        for task in tasks
    )

    build = latest_report("build", root)
    tests = latest_report("tests", root)
    quality = latest_report("quality", root)
    pipeline = latest_report("pipeline", root)

    return {
        "project_id": project_id,

        "workflow": live_workflow(root),
        "generation": {
            "total": len(tasks),
            "completed": completed,
            "success": bool(tasks) and (
                completed == len(tasks)
            ),
        },

        "build": build,
        "tests": tests,
        "quality": quality,
        "pipeline": pipeline,
        "deliveries": delivery_records(project_id),

        "report_scope": "historical",
    }
