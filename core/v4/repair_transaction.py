import os
import tempfile

from pathlib import Path

from core.v4.repair_policy import (
    validate_repair_path,
)


class RepairTransaction:

    def __init__(self, project_path):

        self.root = Path(project_path).resolve()

        self.originals = {}
        self.written = {}

        self.committed = False

    def write_atomic(self, target, content):

        fd, temporary = tempfile.mkstemp(
            dir=target.parent,
            prefix=".repair-",
        )

        try:

            with os.fdopen(fd, "wb") as file:

                file.write(content)

                file.flush()

                os.fsync(file.fileno())

            os.chmod(
                temporary,
                target.stat().st_mode & 0o777,
            )

            os.replace(temporary, target)

        finally:

            Path(temporary).unlink(
                missing_ok=True
            )

    def apply(self, changes):

        for filename, content in changes.items():

            target = validate_repair_path(
                self.root,
                filename,
            )

            if filename not in self.originals:

                self.originals[filename] = (
                    target.read_bytes()
                )

            if filename in self.written and target.read_bytes() != self.written[filename]:
                raise RuntimeError("修复目标已发生外部变化")
            data = content.encode("utf-8")
            self.write_atomic(target, data)
            self.written[filename] = data

    def rollback(self):

        conflicts = []
        for filename, written in self.written.items():
            try:
                target = validate_repair_path(self.root, filename)
                if target.read_bytes() != written:
                    conflicts.append(filename)
                    continue
                self.write_atomic(target, self.originals[filename])
            except OSError:
                conflicts.append(filename)
        self.originals.clear()
        self.written.clear()
        if conflicts:
            raise RuntimeError("回滚冲突，保留现场: " + ", ".join(conflicts))

    def commit(self):

        self.committed = True
        self.written.clear()
        self.originals.clear()

    def __enter__(self):

        return self

    def __exit__(self, exc_type, exc, tb):

        if not self.committed:

            self.rollback()

        return False
