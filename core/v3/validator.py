import hashlib
from pathlib import Path


def safe_path(project_path, filename):
    root = Path(project_path).resolve()
    path = (root / filename).resolve()

    if not path.is_relative_to(root):
        raise PermissionError("非法文件路径")

    return path


def file_hash(path):
    path = Path(path)

    if not path.is_file():
        return None

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def snapshot(project_path, files):
    return {
        filename: file_hash(
            safe_path(project_path, filename)
        )
        for filename in files
    }


def valid_file_body(filename, raw):
    # An explicit zero-byte package marker is legal; no other empty files.
    return bool(raw.strip()) or (not raw and Path(filename).name == '__init__.py')


def validate_deliverables(project_path, files):
    errors = []

    if not files:
        return False, ["任务未定义交付物"]

    for filename in files:
        path = safe_path(
            project_path, filename
        )

        if not path.is_file():
            errors.append(
                f"缺少文件: {filename}"
            )
            continue

        if not valid_file_body(filename, path.read_bytes()):
            errors.append(
                f"空文件: {filename}"
            )

    return not errors, errors


def compare_changes(before, after):
    return [
        filename
        for filename in after
        if before.get(filename) != after[filename]
    ]


def write_if_changed(
    project_path,
    filename,
    content
):
    path = safe_path(project_path, filename)

    data = content.encode("utf-8")

    if path.is_file():
        if path.read_bytes() == data:
            return "unchanged"

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    path.write_bytes(data)

    return "written"
