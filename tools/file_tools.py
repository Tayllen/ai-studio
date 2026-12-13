from pathlib import Path
from langchain_core.tools import tool


def create_file_tools(project_path, role, scope=None):

    root = Path(project_path).resolve()

    permissions = {
        "manager": ["docs"],
        "designer": ["design"],
        "frontend": ["frontend"],
        "backend": ["backend"],
        "tester": ["tests"]
    }

    allowed = permissions[role]

    def safe_path(filename, write=False):
        path = (root / filename).resolve()

        if not path.is_relative_to(root):
            raise PermissionError("禁止访问项目外部文件")

        relative = path.relative_to(root)

        if not relative.parts:
            raise PermissionError("无效路径")

        if relative.parts[0] not in [
            "docs", "design", "frontend",
            "backend", "tests"
        ]:
            raise PermissionError("禁止访问该目录")

        if write and relative.parts[0] not in allowed:
            raise PermissionError("没有该目录的写入权限")


        if write and scope:
            scope_root = (root / scope).resolve()

            if not scope_root.is_relative_to(root):
                raise PermissionError("非法工作目录")

            if not path.is_relative_to(scope_root):
                raise PermissionError("禁止修改其他客户端文件")

        return path

    @tool
    def list_files() -> str:
        """列出当前项目中已有的文件。"""
        files = []

        for folder in [
            "docs", "design", "frontend",
            "backend", "tests"
        ]:
            for path in (root / folder).rglob("*"):
                if path.is_file() and not path.is_symlink():
                    if path.resolve().is_relative_to(root):
                        files.append(
                            str(path.relative_to(root))
                        )

        return "\n".join(files[:500]) or "暂无文件"

    @tool
    def read_file(filename: str) -> str:
        """读取项目文件的文本内容。"""
        path = safe_path(filename)

        if not path.is_file():
            return "文件不存在"

        if path.stat().st_size > 200000:
            return "文件过大，无法一次读取"

        return path.read_text(encoding="utf-8")

    @tool
    def write_file(filename: str, content: str) -> str:
        """创建或覆盖自己负责目录中的源代码文件。"""
        path = safe_path(filename, write=True)

        path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        path.write_text(
            content,
            encoding="utf-8"
        )

        return f"文件已保存: {filename}"

    @tool
    def edit_file(
        filename: str,
        old_text: str,
        new_text: str
    ) -> str:
        """将文件中唯一匹配的旧代码替换为新代码。"""
        path = safe_path(filename, write=True)

        content = path.read_text(encoding="utf-8")

        if not old_text or content.count(old_text) != 1:
            return "修改失败：旧代码必须唯一匹配"

        content = content.replace(
            old_text,
            new_text,
            1
        )

        path.write_text(content, encoding="utf-8")

        return f"文件已修改: {filename}"

    @tool
    def create_directory(dirname: str) -> str:
        """在自己负责的目录内创建子目录。"""
        path = safe_path(dirname, write=True)

        path.mkdir(
            parents=True,
            exist_ok=True
        )

        return f"目录已创建: {dirname}"

    @tool
    def search_code(keyword: str) -> str:
        """搜索项目文件中包含指定关键词的代码。"""
        results = []

        for filename in list_files.invoke({}).splitlines():
            try:
                path = safe_path(filename)

                if path.stat().st_size > 200000:
                    continue

                lines = path.read_text(
                    encoding="utf-8"
                ).splitlines()

                for number, line in enumerate(lines, 1):
                    if keyword in line:
                        results.append(
                            f"{filename}:{number}: {line}"
                        )

                    if len(results) >= 50:
                        return "\n".join(results)

            except (OSError, UnicodeError, PermissionError):
                continue

        return "\n".join(results) or "没有匹配结果"

    return [
        list_files,
        read_file,
        write_file,
        edit_file,
        create_directory,
        search_code
    ]
