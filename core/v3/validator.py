import hashlib
from pathlib import Path

from core.v4.file_policy import (UnsafeTemplate, is_env_template, read_env_template,
                                 safe_source_path, valid_env_template)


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

    data = read_env_template(path) if is_env_template(path.name) else path.read_bytes()
    return hashlib.sha256(data).hexdigest()


def snapshot(project_path, files):
    root = Path(project_path).resolve()
    hashes = {}
    for filename in files:
        if not safe_source_path(filename):
            raise PermissionError('非法交付路径')
        path = root / filename
        if path.resolve() != path or (path.exists() and not path.is_file()):
            raise PermissionError('交付路径含链接或非普通文件')
        hashes[filename] = file_hash(path)
    return hashes


def valid_file_body(filename, raw):
    if is_env_template(filename):
        return valid_env_template(raw)
    # An explicit zero-byte package marker is legal; no other empty files.
    return bool(raw.strip()) or (not raw and Path(filename).name == '__init__.py')


def validate_deliverables(project_path, files):
    errors = []

    if not files:
        return False, ["任务未定义交付物"]

    for filename in files:
        if not safe_source_path(filename):
            errors.append('非法交付路径')
            continue
        path = safe_path(project_path, filename)
        if path != Path(project_path).resolve() / filename:
            errors.append('交付文件含链接')
            continue
        if not path.is_file():
            errors.append(
                f"缺少文件: {filename}"
            )
            continue

        if is_env_template(filename):
            try:
                read_env_template(path)
            except UnsafeTemplate as exc:
                errors.append(str(exc))
        elif not valid_file_body(filename, path.read_bytes()):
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
    if not safe_source_path(filename):
        raise PermissionError('非法交付路径')
    path = safe_path(project_path, filename)
    if path != Path(project_path).resolve() / filename:
        raise PermissionError('交付路径含链接')
    data = content.encode("utf-8")
    if is_env_template(filename):
        if not valid_env_template(content):
            raise UnsafeTemplate()
        if path.exists() and read_env_template(path) == data:
            return "unchanged"
    elif path.is_file() and path.read_bytes() == data:
        return "unchanged"

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    path.write_bytes(data)

    return "written"
