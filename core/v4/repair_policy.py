from pathlib import Path, PurePosixPath


MAX_REPAIR_FILES = 5

MAX_FILE_BYTES = 200000

MAX_CONTEXT_CHARS = 40000

ALLOWED_SUFFIXES = {
    ".py",
    ".go",
    ".php",
    ".java",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".vue",
    ".html",
    ".css",
    ".rs",
    ".dart",
}

FORBIDDEN_DIRS = {
    ".git",
    ".venv",
    ".codex",
    ".openclaw",
    ".ssh",
    "tests",
    "test",
    "__pycache__",
    "node_modules",
    "vendor",
    "logs",
    "config",
    "secrets",
    "build",
    "dist",
    "target",
}

FORBIDDEN_NAMES = {
    "conftest.py",
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "auth.json",
    "credentials.json",
}


def validate_repair_path(root, filename):

    root = Path(root).resolve()

    relative = PurePosixPath(filename)

    if (
        relative.is_absolute()
        or ".." in relative.parts
        or relative.as_posix() != filename
    ):
        raise PermissionError("非法修复路径")

    if any(
        part.startswith(".")
        or part.lower() in FORBIDDEN_DIRS
        for part in relative.parts
    ):
        raise PermissionError("禁止修改受保护目录")

    name = relative.name.lower()

    if relative.name in FORBIDDEN_NAMES:
        raise PermissionError("禁止修改受保护文件")

    if (
        name.startswith("test")
        or name.endswith("_test.go")
        or name.endswith("_test.php")
        or ".test." in name
        or ".spec." in name
    ):
        raise PermissionError("禁止修改测试文件")

    if relative.suffix.lower() not in ALLOWED_SUFFIXES:
        raise PermissionError("不允许修改此文件类型")

    target = root

    for part in relative.parts:

        target = target / part

        if target.is_symlink():
            raise PermissionError("禁止通过链接修改文件")

    target = target.resolve()

    if not target.is_relative_to(root):
        raise PermissionError("修复路径越权")

    if not target.is_file():
        raise PermissionError("禁止创建未授权文件")

    return target
