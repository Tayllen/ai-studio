import re
import unicodedata

from pathlib import PurePosixPath
from core.v3.task_executor import SCOPES
from core.v4.file_policy import safe_source_path


class UnsafeDeliverable(ValueError):
    """Keep model text and absolute paths out of the public failure summary."""

    def __init__(self, task_id, filename, *, conflict=False):
        label = '交付路径冲突' if conflict else '交付路径不允许'
        if len(task_id) > 128:
            task_id = 'unknown'
        show = (isinstance(filename, str) and len(filename) <= 160
                and filename.startswith(tuple(SCOPES.values())) and '..' not in filename.split('/')
                and re.fullmatch(r'[\w./-]+', filename))
        super().__init__(f'任务 {task_id}：{label}' + (f'（{filename}）' if show else '')
                         + '。请检查目录、保留文件名与敏感配置；配置示例只允许 .env.example 空值模板。')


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

        if not isinstance(task["deliverables"], list) or not task["deliverables"]:
            raise ValueError(f"任务缺少交付物: {task_id}")

        for filename in task["deliverables"]:

            if not safe_source_path(filename) or not filename.startswith(SCOPES[role]):
                raise UnsafeDeliverable(task_id, filename)

            # Match the archive reader even on case-sensitive development hosts.
            alias = unicodedata.normalize('NFC', filename.casefold())
            if alias in owners:
                raise UnsafeDeliverable(task_id, filename, conflict=True)
            owners[alias] = (task_id, filename)

    for alias, (task_id, filename) in owners.items():
        if any(parent.as_posix() in owners for parent in PurePosixPath(alias).parents):
            raise UnsafeDeliverable(task_id, filename, conflict=True)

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
