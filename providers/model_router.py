import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from providers.codex_provider import CodexProvider
from providers.openrouter_provider import OpenRouterProvider

ROOT = Path(__file__).resolve().parent.parent


# Only the synchronous Dashboard planning call gets this policy. The CLI,
# development, design and verification keep their own execution semantics.
_planning = ContextVar('dashboard_planning', default=None)


@contextmanager
def manager_planning(activity):
    token = _planning.set(activity)
    try:
        yield
    finally:
        _planning.reset(token)


def check_planning_cancelled():
    activity = _planning.get()
    if activity is not None and activity.cancel_requested():
        from providers.planning_process import PlanningCancelled
        raise PlanningCancelled()


class ModelRouter:

    def __init__(self):
        self.config_path = ROOT / "config/models_v3.json"

    def get_provider(self, role):
        configs = json.loads(
            self.config_path.read_text(encoding="utf-8")
        )

        config = configs[role]
        provider = config["provider"]
        model = config.get("model")

        print(
            f"[模型路由] {role}: "
            f"{provider} / {model or 'default'}",
            flush=True
        )

        if provider == "codex":
            return CodexProvider(model=model, planning=_planning.get() if role == 'manager' else None)

        if provider == "openrouter":
            return OpenRouterProvider(
                model=model or "openrouter/free"
            )

        raise ValueError(f"不支持的供应商: {provider}")

    def invoke(self, role, prompt):
        return self.get_provider(role).invoke(prompt)
