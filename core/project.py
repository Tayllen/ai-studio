import logging
from datetime import datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent


def create_project():
    project_id = (
        datetime.now().strftime("%Y%m%d_%H%M%S")
        + "_" + uuid4().hex[:6]
    )

    path = ROOT / "workspace" / project_id

    for folder in [
        "docs",
        "design",
        "frontend",
        "backend",
        "tests",
        "logs"
    ]:
        (path / folder).mkdir(
            parents=True,
            exist_ok=True
        )

    return project_id, str(path)


def save_file(project_path, filename, content):
    path = Path(project_path) / filename

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    path.write_text(
        str(content),
        encoding="utf-8"
    )

    return str(path)


def create_logger(project_path):
    logger = logging.getLogger(project_path)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        handler = logging.FileHandler(
            Path(project_path) / "logs/run.log",
            encoding="utf-8"
        )

        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(message)s"
        ))

        logger.addHandler(handler)
        logger.addHandler(logging.StreamHandler())

    return logger
