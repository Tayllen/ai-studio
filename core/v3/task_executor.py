import hashlib
import json
import time
import re
from pathlib import Path

from providers.model_router import ModelRouter
from core.v4.run_control import StopWorkflow

from core.v3.context_manager import ContextManager

from core.v3.validator import (
    safe_path,
    snapshot,
    compare_changes,
    write_if_changed,
    validate_deliverables
)


SCOPES = {
    "designer": "design/",
    "frontend_app": "frontend/app/",
    "frontend_web": "frontend/web/",
    "frontend_h5": "frontend/h5/",
    "frontend_admin": "frontend/admin/",
    "backend": "backend/",
    "tester": "tests/"
}


class TaskExecutor:

    def __init__(
        self,
        project_path,
        store,
        router=None,
        *, create_only=False,
    ):
        self.create_only = create_only

        self.root = Path(project_path).resolve()
        self.store = store

        self.router = (
            router if router is not None
            else ModelRouter()
        )

        self.context = ContextManager(
            self.root,
            store
        )

    def parse_response(self, content):

        content = content.strip()

        if content.startswith("```"):

            lines = content.splitlines()

            if lines[-1].strip() == "```":
                content = "\n".join(lines[1:-1])

        result = json.loads(content)

        if not isinstance(result, dict):
            raise ValueError("交付结果必须是JSON对象")

        if not isinstance(result.get("files"), list):
            raise ValueError("缺少files数组")

        return result

    def validate_response(self, task, result):

        expected = set(task["deliverables"])

        scope = SCOPES[task["role"]]

        received = {}

        for item in result["files"]:

            filename = item["path"]
            content = item["content"]

            if not isinstance(filename, str):
                raise ValueError("文件路径无效")

            if not isinstance(content, str):
                raise ValueError("文件内容必须是文本")

            path = Path(filename)

            if (
                path.is_absolute()
                or ".." in path.parts
                or filename != path.as_posix()
            ):
                raise PermissionError("非法文件路径")

            if not filename.startswith(scope):
                raise PermissionError(
                    f"目录越权: {filename}"
                )

            if filename not in expected:
                raise PermissionError(
                    f"非任务交付文件: {filename}"
                )

            if filename in received:
                raise ValueError(
                    f"交付文件重复: {filename}"
                )

            if not content.strip():
                raise ValueError(
                    f"文件内容为空: {filename}"
                )

            if len(content) > 200000:
                raise ValueError(
                    f"文件内容过大: {filename}"
                )

            target = safe_path(
                self.root,
                filename
            )

            scope_root = safe_path(
                self.root,
                scope
            )

            if not target.is_relative_to(scope_root):
                raise PermissionError("目录越权")

            if target.relative_to(
                self.root
            ).as_posix() != filename:
                raise PermissionError(
                    "禁止通过链接重定向文件路径"
                )

            if target.suffix == ".py":
                compile(
                    content,
                    filename,
                    "exec"
                )

            if target.suffix == ".json":
                json.loads(content)

            received[filename] = content

        missing = expected - set(received)

        if missing:
            raise RuntimeError(
                "缺少交付文件: "
                + ", ".join(sorted(missing))
            )

        return received

    def execute(self, task, plan, requirement):

        task_id = task["id"]

        if not re.fullmatch(
            r"[A-Za-z0-9_-]+",
            task_id
        ):
            raise ValueError("非法任务编号")

        if not self.store.claim_task(task_id):
            return False

        started = time.monotonic()

        log_dir = self.root / "logs" / "tasks"
        log_dir.mkdir(parents=True, exist_ok=True)

        attempt = task["attempts"] + 1

        log_path = log_dir / (
            f"{task_id}_{attempt}.jsonl"
        )

        def log(event, **data):

            record = {
                "event": event,
                "task": task_id,
                **data
            }

            with log_path.open(
                "a", encoding="utf-8"
            ) as f:

                f.write(
                    json.dumps(
                        record,
                        ensure_ascii=False
                    ) + "\n"
                )

            print(
                f"[{task_id}] {event}",
                flush=True
            )

        try:

            log(
                "开始执行",
                role=task["role"],
                title=task["title"]
            )

            before = snapshot(
                self.root,
                task["deliverables"]
            )

            if self.create_only and any(value is not None for value in before.values()):
                raise RuntimeError("目标文件已存在，未自动覆盖")

            context = self.context.build(
                task,
                plan,
                requirement
            )

            prompt = context + """

你只负责当前任务，不负责整个项目。

必须遵守：

1. 只生成当前任务指定的交付文件。
2. 不得增加其他文件。
3. 不得修改其他任务负责的文件。
4. 输出完整文件内容，不输出省略代码。
5. 不执行任何终端命令。
6. 不要反复自我审查或重新开发。
7. 不虚构编译及测试结果。
8. 只返回合法JSON。
9. 不要读取账户认证文件或密钥。

返回格式：

{
  "summary": "任务交付说明",
  "files": [
    {
      "path": "指定文件路径",
      "content": "完整文件内容"
    }
  ]
}

所有文件都必须包含完整内容。
交付后立即结束当前任务。
"""

            response = self.router.invoke(
                task["role"],
                prompt
            )

            response_path = log_dir / (
                f"{task_id}_{attempt}_response.txt"
            )

            response_path.write_text(
                response,
                encoding="utf-8"
            )

            result = self.parse_response(response)

            # 先检查全部交付物，再写入
            files = self.validate_response(
                task,
                result
            )

            if snapshot(self.root, task["deliverables"]) != before:
                raise RuntimeError("生成期间交付文件已被修改，保留现场")

            for filename, content in files.items():

                if self.create_only:
                    target = self.root / filename
                    if target.resolve() != target or not target.is_relative_to(self.root):
                        raise PermissionError("交付路径已发生变化")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as output:
                        output.write(content.encode("utf-8"))
                    status = "written"
                else:
                    status = write_if_changed(self.root, filename, content)

                log(
                    "文件交付",
                    filename=filename,
                    status=status
                )

            passed, errors = validate_deliverables(
                self.root,
                task["deliverables"]
            )

            if not passed:
                raise RuntimeError(
                    "; ".join(errors)
                )

            after = snapshot(
                self.root,
                task["deliverables"]
            )

            if after != {name: hashlib.sha256(text.encode("utf-8")).hexdigest()
                         for name, text in files.items()}:
                raise RuntimeError("交付内容写入后发生变化")

            changed = compare_changes(
                before,
                after
            )

            report = {
                "summary": result.get("summary", ""),
                "changed_files": changed,
                "deliverable_sha256": after,
                "validation": "basic_passed",
                "build": "not_executed",
                "tests": "not_executed"
            }

            self.store.set_status(
                task_id,
                "completed",
                result=json.dumps(
                    report,
                    ensure_ascii=False
                )
            )

            log(
                "交付完成",
                changed_files=changed,
                elapsed=round(
                    time.monotonic() - started,
                    2
                )
            )

            return True

        except StopWorkflow:
            # A request arrived while waiting for a model slot, before invoking it.
            self.store.set_status(task_id, "pending")
            raise

        except Exception as e:

            self.store.set_status(
                task_id,
                "failed",
                error=str(e)
            )

            log(
                "任务失败",
                error=str(e)
            )

            return False
