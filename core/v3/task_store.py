import json
import sqlite3
from contextlib import closing
from pathlib import Path
from datetime import datetime


class TaskStore:

    def __init__(self, project_path):
        self.root = Path(project_path).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "tasks.db"
        self.init_db()

    def connect(self):
        conn = sqlite3.connect(
            self.db_path,
            timeout=30
        )
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self):
        with closing(self.connect()) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    dependencies TEXT NOT NULL,
                    deliverables TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    attempts INTEGER DEFAULT 0,
                    result TEXT,
                    error TEXT,
                    created_at TEXT,
                    updated_at TEXT
                )
            """)

    def add_task(self, task):
        now = datetime.now().isoformat()

        with closing(self.connect()) as conn, conn:
            conn.execute("""
                INSERT INTO tasks (
                    id, role, title, description,
                    dependencies, deliverables,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                task["id"],
                task["role"],
                task["title"],
                task["description"],
                json.dumps(task["dependencies"]),
                json.dumps(task["deliverables"]),
                now,
                now
            ))

    def get_tasks(self):
        with closing(self.connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY rowid"
            ).fetchall()

        tasks = []

        for row in rows:
            task = dict(row)

            task["dependencies"] = json.loads(
                task["dependencies"]
            )

            task["deliverables"] = json.loads(
                task["deliverables"]
            )

            tasks.append(task)

        return tasks

    def get_ready_tasks(self):
        tasks = self.get_tasks()

        completed = {
            t["id"] for t in tasks
            if t["status"] == "completed"
        }

        return [
            t for t in tasks
            if t["status"] == "pending"
            and set(t["dependencies"]) <= completed
        ]

    def claim_task(self, task_id):
        with closing(self.connect()) as conn, conn:
            cursor = conn.execute("""
                UPDATE tasks
                SET status = 'running',
                    attempts = attempts + 1,
                    updated_at = ?
                WHERE id = ?
                AND status = 'pending'
            """, (
                datetime.now().isoformat(),
                task_id
            ))

            return cursor.rowcount == 1

    def claim_correction(self, task_id, attempt):
        """Count the extra model attempt without releasing the in-flight task."""
        with closing(self.connect()) as conn, conn:
            return conn.execute("""
                UPDATE tasks SET attempts = attempts + 1, updated_at = ?
                WHERE id = ? AND status = 'running' AND attempts = ?
            """, (datetime.now().isoformat(), task_id, attempt)).rowcount == 1

    def set_status(
        self,
        task_id,
        status,
        result=None,
        error=None
    ):
        allowed = {
            "pending", "running",
            "completed", "failed", "blocked"
        }

        if status not in allowed:
            raise ValueError("无效任务状态")

        with closing(self.connect()) as conn, conn:
            conn.execute("""
                UPDATE tasks
                SET status = ?,
                    result = ?,
                    error = ?,
                    updated_at = ?
                WHERE id = ?
            """, (
                status,
                result,
                error,
                datetime.now().isoformat(),
                task_id
            ))

    def recover_interrupted(self):
        with closing(self.connect()) as conn, conn:
            conn.execute("""
                UPDATE tasks
                SET status = 'pending',
                    updated_at = ?
                WHERE status = 'running'
            """, (
                datetime.now().isoformat(),
            ))

    def summary(self):
        result = {}

        for task in self.get_tasks():
            status = task["status"]

            result[status] = (
                result.get(status, 0) + 1
            )

        return result
