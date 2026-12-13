import fcntl

from pathlib import Path
from contextlib import contextmanager


ROOT = Path(__file__).resolve().parents[2]

GLOBAL_LOCK = ROOT / "workspace/.v4-global.lock"


@contextmanager
def execution_lock(path=GLOBAL_LOCK):

    path = Path(path)

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with path.open("a+") as lock:

        try:

            fcntl.flock(
                lock.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )

        except BlockingIOError:

            raise RuntimeError(
                "已有Agent执行进程正在运行"
            )

        try:

            yield

        finally:

            fcntl.flock(
                lock.fileno(),
                fcntl.LOCK_UN,
            )
