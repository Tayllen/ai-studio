import json
import sqlite3

from contextlib import contextmanager
from datetime import datetime

from core.v3.task_store import TaskStore as V3TaskStore


class TaskStore(V3TaskStore):

    def connect(self):

        conn = sqlite3.connect(
            self.db_path,
            timeout=30,
        )

        conn.row_factory = sqlite3.Row

        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")

        return conn

    @contextmanager
    def session(self):

        conn = self.connect()

        try:

            yield conn

            conn.commit()

        except BaseException:

            conn.rollback()

            raise

        finally:

            conn.close()

    def init_db(self):

        super().init_db()

        with self.session() as conn:

            mode = conn.execute(
                "PRAGMA journal_mode=WAL"
            ).fetchone()[0]

            if mode.lower() != "wal":

                raise RuntimeError(
                    "SQLite WAL模式启用失败"
                )

            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS
                idx_tasks_status
                ON tasks(status)
                """
            )

    def claim_task(self, task_id):

        with self.session() as conn:

            conn.execute("BEGIN IMMEDIATE")

            row = conn.execute(
                """
                SELECT status, dependencies
                FROM tasks
                WHERE id = ?
                """,
                (task_id,),
            ).fetchone()

            if row is None:

                return False

            if row["status"] != "pending":

                return False

            dependencies = json.loads(
                row["dependencies"]
            )

            for dep_id in dependencies:

                dep = conn.execute(
                    """
                    SELECT status
                    FROM tasks
                    WHERE id = ?
                    """,
                    (dep_id,),
                ).fetchone()

                if (
                    dep is None
                    or dep["status"] != "completed"
                ):

                    return False

            cursor = conn.execute(
                """
                UPDATE tasks
                SET status = 'running',
                    attempts = attempts + 1,
                    updated_at = ?
                WHERE id = ?
                AND status = 'pending'
                """,
                (
                    datetime.now().isoformat(),
                    task_id,
                ),
            )

            return cursor.rowcount == 1

    def defer_attempt(self, task_id, attempt, marker):
        """Release just the current unfulfilled model call, never a completed sibling."""
        with self.session() as db:
            changed = db.execute("""UPDATE tasks SET status='pending', attempts=attempts-1,
                updated_at=?, result=NULL, error=? WHERE id=? AND status='running'
                AND attempts=? AND attempts>0""",
                (datetime.now().isoformat(), marker, task_id, attempt)).rowcount
            if changed != 1:
                raise RuntimeError('任务断点与当前尝试不一致，拒绝重置')

    def mark_blocked_tasks(self, *, deferred=()):

        blocked = []

        while True:

            tasks = self.get_tasks()

            statuses = {
                task["id"]: task["status"]
                for task in tasks
            }

            changed = False

            for task in tasks:

                if task["status"] != "pending" or task["id"] in deferred:

                    continue

                failed_dependencies = [
                    dep
                    for dep in task["dependencies"]
                    if statuses.get(dep) in (
                        "failed",
                        "blocked",
                    )
                ]

                if failed_dependencies:

                    self.set_status(
                        task["id"],
                        "blocked",
                        error=(
                            "依赖任务未完成: "
                            + ", ".join(
                                failed_dependencies
                            )
                        ),
                    )

                    blocked.append(task["id"])

                    changed = True

            if not changed:

                break

        return blocked

    def retry_failed_tasks(self, *, deferred=()):

        with self.session() as conn:

            excluded = ' AND id NOT IN (' + ','.join('?' for _ in deferred) + ')' if deferred else ''
            cursor = conn.execute(
                """
                UPDATE tasks
                SET status = 'pending',
                    error = NULL,
                    result = NULL,
                    updated_at = ?
                WHERE status IN (
                    'failed',
                    'blocked'
                )
                """ + excluded,
                (
                    datetime.now().isoformat(), *deferred,
                ),
            )

            return cursor.rowcount

    def database_status(self):

        with self.session() as conn:

            journal_mode = conn.execute(
                "PRAGMA journal_mode"
            ).fetchone()[0]

            integrity = conn.execute(
                "PRAGMA quick_check"
            ).fetchone()[0]

        return {
            "database": str(self.db_path),
            "journal_mode": journal_mode,
            "integrity": integrity,
            "tasks": self.summary(),
        }
