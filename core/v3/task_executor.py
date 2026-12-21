import hashlib
import json
import time
import re
from pathlib import Path

from providers.model_router import ModelRouter
from providers.failures import ProviderFailure, from_exception
from core.v4.file_policy import SCOPES, UnsafeTemplate, is_env_template, safe_source_path
from core.v4.run_control import StopWorkflow, boundary, generation_event, invoke_development
from core.v3.generation import (
    GenerationError, RETRYABLE, parse_envelope, checked_python, public_issue,
)

from core.v3.context_manager import ContextManager

from core.v3.validator import (
    safe_path,
    snapshot,
    compare_changes,
    write_if_changed,
    validate_deliverables,
    valid_file_body,
)


class TaskExecutor:

    def __init__(
        self,
        project_path,
        store,
        router=None,
        *, create_only=False, previous_issue=None,
    ):
        self.create_only = create_only
        self.previous_issue = previous_issue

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

    def parse_response(self, content, fixes=None):
        return parse_envelope(content, fixes if fixes is not None else [])

    def validate_response(self, task, result, fixes=None):
        if fixes is None:
            fixes = []

        expected = set(task["deliverables"])

        scope = SCOPES[task["role"]]

        received = {}

        for item in result["files"]:

            if not isinstance(item, dict):
                raise GenerationError('shape')
            filename, content = item.get('path'), item.get('content')
            if not isinstance(filename, str) or not isinstance(content, str):
                raise GenerationError('shape')

            if not safe_source_path(filename):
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

            if not valid_file_body(filename, content):
                raise GenerationError('unsafe_template' if is_env_template(filename) else 'empty')
            if len(content) > 200000:
                raise GenerationError('size')
            try:
                content.encode('utf-8')
            except UnicodeEncodeError:
                raise GenerationError('encoding') from None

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

            if target.suffix == '.py':
                content = checked_python(content, filename, fixes)
            elif target.suffix == '.json':
                try:
                    json.loads(content)
                except json.JSONDecodeError as exc:
                    raise GenerationError('file_json', exc.lineno, exc.colno) from None
                except (ValueError, RecursionError):
                    raise GenerationError('file_json') from None
            received[filename] = content

        if expected != received.keys():
            raise GenerationError('missing')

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
        first_attempt = attempt
        # Only a bounded validation marker survives a suspension, never the rejected text.
        correction = self.previous_issue
        marker = task.get('error') or ''
        if marker.startswith(('correction:gen:', 'hint:gen:')):
            issue = public_issue(marker.split(':', 1)[1])
            if issue['code'] in RETRYABLE:
                correction = GenerationError(issue['code'], issue['line'], issue['column'])
                if marker.startswith('correction:'):
                    first_attempt -= 1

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
            if not all(name.startswith(SCOPES[task['role']]) for name in before):
                raise PermissionError('交付目录越权')
            has_template = any(map(is_env_template, before))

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
10. content 只使用一层标准 JSON 转义；不要把源码再次编码成字符串。只有 __init__.py 可为空。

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

            if has_template:
                prompt += ('\n配置模板 .env.example 只能逐行写唯一的 ASCII 环境变量名和等号，例如 API_URL=。'
                           '名称以字母或下划线开头，仅字母数字下划线，最多64字符。等号后必须留空。'
                           '至少一项，不要注释、空格、引号、默认值、示例值或密钥。默认值说明放在已分配的文档中。')

            if task['role'] == 'tester':
                prompt += ('\n按已审批需求独立推导断言，区分各条规则的门槛和计算顺序。'
                           '逐项核对边界值及叠加情况，不要照抄实现结果或放宽断言。')

            # A manual retry can refer to the previous safe diagnosis, never its raw reply.
            hint = correction.correction() if correction else ''
            if self.previous_issue:
                generation_event('manual_retry')
            while True:
                try:
                    response = invoke_development(self.router, task["role"], prompt + hint)
                except (StopWorkflow, ProviderFailure):
                    raise
                except Exception as exc:
                    # Provider failures do not consume a format-correction attempt.
                    raise from_exception(exc) from None

                response_path = log_dir / f"{task_id}_{attempt}_response.txt"
                # Never persist a possibly secret-bearing template response, even on failure.
                if isinstance(response, str) and not has_template:
                    with response_path.open('x', encoding='utf-8', errors='backslashreplace') as out:
                        out.write(response)
                fixes = []
                try:
                    result = self.parse_response(response, fixes)
                    files = self.validate_response(task, result, fixes)
                    break
                except GenerationError as exc:
                    if exc.code not in RETRYABLE or attempt != first_attempt:
                        raise
                    # Only response validation can get one more call. No target was written.
                    if snapshot(self.root, task['deliverables']) != before:
                        raise GenerationError('conflict') from None
                    log('生成校验未通过，限次重试', code=exc.code, line=exc.line, column=exc.column)
                    if not self.store.claim_correction(task_id, attempt):
                        raise GenerationError('conflict') from None
                    attempt += 1
                    log_path = log_dir / f"{task_id}_{attempt}.jsonl"
                    correction = exc
                    hint = exc.correction()
                    generation_event('retry_' + exc.code)
                    log('生成纠正开始', attempt=attempt)
                    boundary()

            if fixes:
                log('生成格式已规范化', fixes=fixes)
                for fix in dict.fromkeys(fixes):
                    generation_event(fix)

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
                "format_fixes": fixes,
                "corrective_retries": attempt - first_attempt,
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
            # No successful reply exists for this attempt. The next claim reuses its
            # number; a previously rejected response keeps its own immutable log.
            if hasattr(self.store, 'defer_attempt'):
                kind = 'correction:' if attempt != first_attempt else 'hint:'
                self.store.defer_attempt(task_id, attempt, kind + correction.marker() if correction else None)
            else:
                self.store.set_status(task_id, "pending")
            raise

        except Exception as e:
            if isinstance(e, (GenerationError, ProviderFailure)):
                error = e.marker()
            elif isinstance(e, UnsafeTemplate):
                error = GenerationError('unsafe_template').marker()
            elif isinstance(e, PermissionError):
                error = GenerationError('scope').marker()
            else:
                error = str(e)

            self.store.set_status(
                task_id,
                "failed",
                error=error
            )

            log(
                "任务失败",
                error=error
            )

            return False
