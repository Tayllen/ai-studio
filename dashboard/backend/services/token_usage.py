import ast
import re
import subprocess

from collections import defaultdict
from datetime import datetime


TOKEN_LINE = re.compile(r"\[Token\]\s*(\{.*\})")


def number(value):

    try:
        return max(0, int(value or 0))

    except (ValueError, TypeError):
        return 0


def normalize_usage(data):

    input_details = (
        data.get("input_token_details") or {}
    )

    output_details = (
        data.get("output_token_details") or {}
    )

    input_tokens = number(
        data.get(
            "input_tokens",
            data.get("prompt_tokens")
        )
    )

    output_tokens = number(
        data.get(
            "output_tokens",
            data.get("completion_tokens")
        )
    )

    cached = number(
        data.get(
            "cached_input_tokens",
            input_details.get("cache_read", 0)
        )
    )

    reasoning = number(
        data.get(
            "reasoning_output_tokens",
            output_details.get("reasoning", 0)
        )
    )

    if "total_tokens" in data:
        total = number(data["total_tokens"])
    else:
        total = input_tokens + output_tokens

    return {
        "input": input_tokens,
        "output": output_tokens,
        "cached": cached,
        "reasoning": reasoning,
        "total": total,
    }


def collect_token_usage(hours=24):

    hours = max(1, min(int(hours), 168))

    result = subprocess.run(
        [
            "journalctl",
            "--user",
            "-u",
            "ai-studio-worker.service",
            "--since",
            f"{hours} hours ago",
            "-n",
            "20000",
            "-o",
            "json",
            "--no-pager",
            "--quiet",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )

    if result.returncode != 0:

        raise RuntimeError("Token记录读取失败")

    import json

    totals = {
        "calls": 0,
        "input": 0,
        "output": 0,
        "cached": 0,
        "reasoning": 0,
        "total": 0,
    }

    providers = defaultdict(
        lambda: {
            "calls": 0,
            "input": 0,
            "output": 0,
            "cached": 0,
            "reasoning": 0,
            "total": 0,
        }
    )

    hourly = defaultdict(int)

    records = []

    for line in result.stdout.splitlines():

        try:

            row = json.loads(line)

            message = row.get("MESSAGE", "")

            if not isinstance(message, str):
                continue

            match = TOKEN_LINE.search(message)

            if not match:
                continue

            if len(match.group(1)) > 16000:
                continue

            data = ast.literal_eval(
                match.group(1)
            )

            if not isinstance(data, dict):
                continue

            usage = normalize_usage(data)

            # 根据目前两个Provider实际日志结构识别。
            # 无法识别时显示unknown，不猜测Agent归属。

            if (
                "cached_input_tokens" in data
                or "reasoning_output_tokens" in data
            ):

                provider = "codex"

            elif (
                "input_token_details" in data
                or "output_token_details" in data
            ):

                provider = "openrouter"

            else:

                provider = "unknown"

            timestamp = int(
                row.get("__REALTIME_TIMESTAMP", 0)
            ) / 1000000

            time_text = datetime.fromtimestamp(
                timestamp
            ).strftime("%Y-%m-%d %H:%M:%S")

            totals["calls"] += 1

            providers[provider]["calls"] += 1

            for key, value in usage.items():

                totals[key] += value

                providers[provider][key] += value

            bucket = datetime.fromtimestamp(
                timestamp
            ).strftime("%m-%d %H:00")

            hourly[bucket] += usage["total"]

            records.append({
                "id": row.get("__CURSOR"),
                "time": time_text,
                "provider": provider,
                **usage,
            })

        except (
            ValueError,
            SyntaxError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
        ):

            continue

    return {
        "hours": hours,
        "totals": totals,
        "providers": dict(providers),
        "history": [
            {
                "time": time_text,
                "total": total,
            }
            for time_text, total in sorted(
                hourly.items()
            )
        ],
        "records": records[-500:][::-1],
        "scope": "worker_journal",
        "record_limit": 20000,
        "provider_attribution": "inferred_from_schema",
    }
