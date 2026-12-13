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

            self.write_atomic(
                target,
                content.encode("utf-8"),
            )

    def rollback(self):

        for filename, content in self.originals.items():

            target = validate_repair_path(
                self.root,
                filename,
            )

            self.write_atomic(
                target,
                content,
            )

        self.originals.clear()

    def commit(self):

        self.committed = True

        self.originals.clear()

    def __enter__(self):

        return self

    def __exit__(self, exc_type, exc, tb):

        if not self.committed:

            self.rollback()

        return False
