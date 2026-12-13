import sqlite3
import json

from collections import Counter
from contextlib import closing

from dashboard.backend.settings import WORKSPACE_DIR


def read_tasks(root):

    db = root / "tasks.db"

    if not db.is_file() or db.is_symlink():
        return []

    with closing(sqlite3.connect(
        db.as_uri() + "?mode=ro",
        uri=True,
        timeout=3,
    )) as conn:

        conn.row_factory = sqlite3.Row

        conn.execute("PRAGMA query_only=ON")

        rows = conn.execute("""
            SELECT id, role, title, status,
                   attempts, dependencies,
                   created_at, updated_at
            FROM tasks
            ORDER BY rowid
        """).fetchall()

        tasks = []

        for row in rows:

            task = dict(row)

            task["dependencies"] = json.loads(
                task["dependencies"]
            )

            tasks.append(task)

        return tasks


def list_projects():

    projects = []
    unavailable = []

    if not WORKSPACE_DIR.is_dir():

        return {
            "projects": [],
            "unavailable": [],
        }

    for root in sorted(
        WORKSPACE_DIR.iterdir(),
        reverse=True,
    ):

        if root.is_symlink():
            continue

        if not root.is_dir():
            continue

        if not (
            root / "docs/project_v3.json"
        ).is_file():
            continue

        try:

            tasks = read_tasks(root)

        except (
            sqlite3.Error,
            OSError,
            ValueError,
            TypeError,
        ):

            unavailable.append(root.name)
            continue

        stats = Counter(
            task["status"]
            for task in tasks
        )

        total = len(tasks)

        completed = stats.get("completed", 0)

        running = stats.get("running", 0)

        failed = stats.get("failed", 0)

        blocked = stats.get("blocked", 0)

        if running:
            status = "running"
        elif failed or blocked:
            status = "failed"
        elif total and completed == total:
            status = "generated"
        else:
            status = "pending"

        agents = {}

        for task in tasks:

            role = task["role"]

            agent = agents.setdefault(role, {
                "total": 0,
                "completed": 0,
                "running": 0,
                "failed": 0,
                "pending": 0,
                "blocked": 0,
                "current_tasks": [],
            })

            agent["total"] += 1

            state = task["status"]

            if state in (
                "completed", "running", "failed",
                "pending", "blocked",
            ):

                agent[state] += 1

            if state == "running":

                agent["current_tasks"].append(
                    task["title"]
                )

        for agent in agents.values():

            agent["progress"] = round(
                agent["completed"]
                / agent["total"] * 100
            )

        projects.append({
            "id": root.name,
            "status": status,
            "total": total,
            "completed": completed,
            "running": running,
            "failed": failed,
            "blocked": blocked,
            "pending": stats.get("pending", 0),
            "progress": round(
                completed / total * 100
            ) if total else 0,
            "agents": agents,
        })

    return {
        "projects": projects,
        "unavailable": unavailable,
    }


def project_detail(project_id):

    import re

    if not re.fullmatch(
        r"[A-Za-z0-9_-]+",
        project_id,
    ):
        raise ValueError("非法项目编号")

    path = WORKSPACE_DIR / project_id

    if path.is_symlink():

        raise ValueError("禁止访问链接项目")

    root = path.resolve()

    if root.parent != WORKSPACE_DIR.resolve():

        raise ValueError("项目路径越权")

    docs = root / "docs"

    if docs.is_symlink():

        raise ValueError("非法文档目录")

    plan = docs / "project_v3.json"

    if plan.is_symlink() or not plan.is_file():

        raise FileNotFoundError("项目不存在")

    tasks = read_tasks(root)

    requirement = docs / "requirements.md"

    requirement_text = ""

    if (
        requirement.is_file()
        and not requirement.is_symlink()
    ):

        with requirement.open(
            encoding="utf-8"
        ) as file:

            requirement_text = file.read(20000)

    return {
        "id": project_id,
        "requirement": requirement_text,
        "tasks": tasks,
        "total": len(tasks),
    }
