import json
import threading
import time

from core.v4.run_control import model_start

from pathlib import Path

from providers.model_router import ModelRouter


ROOT = Path(__file__).resolve().parents[2]

MODEL_CONFIG = ROOT / "config/models_v3.json"

from core.v4.system_config import load_config

_SYSTEM_CONFIG = load_config()

GLOBAL_LIMIT = threading.BoundedSemaphore(
    _SYSTEM_CONFIG["MODEL_GLOBAL_LIMIT"]
)

PROVIDER_LIMITS = {
    "codex": threading.BoundedSemaphore(_SYSTEM_CONFIG["MODEL_CODEX_LIMIT"]),
    "openrouter": threading.BoundedSemaphore(_SYSTEM_CONFIG["MODEL_OPENROUTER_LIMIT"]),
}

COUNTER_LOCK = threading.Lock()

COUNTERS = {
    "active": 0,
    "peak": 0,
    "completed": 0,
    "failed": 0,
}


class LimitedModelRouter:

    def __init__(self, router=None):

        self.router = (
            router
            if router is not None
            else ModelRouter()
        )

    def provider_name(self, role):

        configs = json.loads(
            MODEL_CONFIG.read_text(
                encoding="utf-8"
            )
        )

        return configs[role]["provider"]

    def invoke(self, role, prompt):

        config = json.loads(MODEL_CONFIG.read_text(encoding="utf-8"))[role]
        provider = config["provider"]
        queued = time.monotonic_ns()

        limiter = PROVIDER_LIMITS.get(
            provider
        )

        if limiter is None:

            raise RuntimeError(
                f"未知模型供应商: {provider}"
            )

        with limiter:

            with GLOBAL_LIMIT:
                model_start(provider, config.get("model", ""), (time.monotonic_ns() - queued) // 1_000_000)

                with COUNTER_LOCK:

                    COUNTERS["active"] += 1

                    COUNTERS["peak"] = max(
                        COUNTERS["peak"],
                        COUNTERS["active"],
                    )

                try:

                    result = self.router.invoke(
                        role,
                        prompt,
                    )

                    with COUNTER_LOCK:

                        COUNTERS["completed"] += 1

                    return result

                except Exception:

                    with COUNTER_LOCK:

                        COUNTERS["failed"] += 1

                    raise

                finally:

                    with COUNTER_LOCK:

                        COUNTERS["active"] -= 1

    def status(self):

        with COUNTER_LOCK:

            return dict(COUNTERS)
