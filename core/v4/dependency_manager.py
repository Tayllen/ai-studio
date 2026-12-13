import re

from pathlib import PurePosixPath
from core.v3.task_executor import SCOPES


def validate_tasks(tasks):

    by_id = {}
    owners = {}

    if not tasks:
        raise ValueError("任务列表为空")

    for task in tasks:

        task_id = task["id"]

        if not re.fullmatch(r"[A-Za-z0-9_-]+", task_id):
            raise ValueError(f"非法任务编号: {task_id}")

        if task_id in by_id:
            raise ValueError(f"重复任务编号: {task_id}")

        by_id[task_id] = task

        role = task["role"]

        if role not in SCOPES:
            raise ValueError(f"未知Agent角色: {role}")

        if not task["deliverables"]:
            raise ValueError(f"任务缺少交付物: {task_id}")

        for filename in task["deliverables"]:

            path = PurePosixPath(filename)

            if (
                path.is_absolute()
                or ".." in path.parts
                or path.as_posix() != filename
            ):
                raise ValueError(f"非法交付路径: {filename}")

            if not filename.startswith(SCOPES[role]):
                raise PermissionError(f"任务目录越权: {filename}")

            if filename in owners:
                raise ValueError(f"交付文件冲突: {filename}")

            owners[filename] = task_id

    for filename in owners:

        for parent in PurePosixPath(filename).parents:

            if parent.as_posix() in owners:
                raise ValueError(f"文件目录冲突: {filename}")

    for task in tasks:

        for dep in task["dependencies"]:

            if dep not in by_id:
                raise ValueError(f"不存在的依赖: {dep}")

    visiting = set()
    completed = set()

    def visit(task_id):

        if task_id in visiting:
            raise ValueError(f"循环依赖: {task_id}")

        if task_id in completed:
            return

        visiting.add(task_id)

        for dep in by_id[task_id]["dependencies"]:
            visit(dep)

        visiting.remove(task_id)
        completed.add(task_id)

    for task_id in by_id:
        visit(task_id)

    return True
