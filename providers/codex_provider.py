import os
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


class CodexProvider:

    def __init__(self, model=None):
        self.model = None if model == "default" else model
        self.home = Path.home() / ".codex-business"

    def invoke(self, prompt):

        env = os.environ.copy()
        env["CODEX_HOME"] = str(self.home)

        # 避免误用API Key认证
        for key in [
            "OPENAI_API_KEY",
            "CODEX_API_KEY",
            "OPENROUTER_API_KEY"
        ]:
            env.pop(key, None)

        command = [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "--sandbox", "read-only",
            "--config", 'approval_policy="never"',
            "--json"
        ]

        if self.model:
            command.extend(["--model", self.model])

        command.append("-")

        messages = []
        usage = {}
        completed = False

        print("[GPT Business] 开始执行", flush=True)

        with TemporaryDirectory(prefix="studio-codex-") as cwd:

            result = subprocess.run(
                command,
                input=prompt,
                cwd=cwd,
                env=env,
                text=True,
                capture_output=True,
                timeout=600
            )

        for line in result.stdout.splitlines():

            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            event_type = event.get("type")

            if event_type == "item.completed":

                item = event.get("item", {})

                if item.get("type") == "agent_message":

                    text = item.get("text", "")

                    if text:
                        messages.append(text)

            elif event_type == "turn.completed":

                completed = True
                usage = event.get("usage", {})

            elif event_type == "turn.failed":

                raise RuntimeError(
                    "Codex任务失败: " + str(event)
                )

        if result.returncode != 0:
            raise RuntimeError(
                "Codex执行异常: " + result.stderr[-2000:]
            )

        if not completed or not messages:
            raise RuntimeError("Codex未正常完成任务")

        print("[GPT Business] 执行完成", flush=True)
        print("[Token]", usage, flush=True)

        return messages[-1]
