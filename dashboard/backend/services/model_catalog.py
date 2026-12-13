import json
import time
import threading

import httpx


CACHE = None

CACHE_TIME = 0

CACHE_LOCK = threading.Lock()

CACHE_TTL = 600


def is_free(model):

    model_id = model.get("id", "")

    pricing = model.get("pricing") or {}

    try:

        return (
            model_id.endswith(":free")
            and float(pricing["prompt"]) == 0
            and float(pricing["completion"]) == 0
        )

    except (
        KeyError,
        ValueError,
        TypeError,
    ):

        return False


def free_models():

    global CACHE
    global CACHE_TIME

    with CACHE_LOCK:

        now = time.monotonic()

        if (
            CACHE is not None
            and now - CACHE_TIME < CACHE_TTL
        ):

            return CACHE

        models = [
            {
                "id": "openrouter/free",
                "name": "OpenRouter Free 自动路由",
                "context_length": None,
                "free": True,
            }
        ]

        try:

            with httpx.Client(
                timeout=12,
                follow_redirects=False,
            ) as client:

                response = client.get(
                    "https://openrouter.ai/api/v1/models"
                )

                response.raise_for_status()

                data = response.json()

            for item in data.get("data", []):

                if not is_free(item):
                    continue

                models.append({
                    "id": item["id"],
                    "name": item.get(
                        "name",
                        item["id"],
                    ),
                    "context_length": item.get(
                        "context_length"
                    ),
                    "free": True,
                })

            CACHE = {
                "available": True,
                "models": models,
                "updated_at": time.time(),
            }

            CACHE_TIME = time.monotonic()

            return CACHE

        except (
            httpx.HTTPError,
            ValueError,
            TypeError,
        ):

            if CACHE is not None:

                return {
                    **CACHE,
                    "available": False,
                    "stale": True,
                }

            return {
                "available": False,
                "models": models,
                "updated_at": None,
            }
