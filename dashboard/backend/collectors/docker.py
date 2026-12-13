import json
import os
import subprocess
import time
import threading


DOCKER_ENV = {
    **os.environ,
    "DOCKER_HOST": (
        f"unix:///run/user/{os.getuid()}/docker.sock"
    ),
}

LOCK = threading.Lock()

CACHE = None

CACHE_TIME = 0


def collect_docker():

    global CACHE
    global CACHE_TIME

    with LOCK:

        now = time.monotonic()

        if CACHE is not None and now - CACHE_TIME < 5:

            return CACHE

        try:

            result = subprocess.run(
                [
                    "docker",
                    "stats",
                    "--no-stream",
                    "--format",
                    "{{json .}}",
                ],
                env=DOCKER_ENV,
                capture_output=True,
                text=True,
                timeout=8,
            )

            if result.returncode != 0:

                raise RuntimeError("Docker统计失败")

            containers = []

            for line in result.stdout.splitlines():

                row = json.loads(line)

                containers.append({
                    "id": row.get("ID"),
                    "name": row.get("Name"),
                    "cpu": row.get("CPUPerc"),
                    "memory": row.get("MemUsage"),
                    "memory_percent": row.get("MemPerc"),
                    "network": row.get("NetIO"),
                    "disk": row.get("BlockIO"),
                    "pids": row.get("PIDs"),
                })

            CACHE = {
                "available": True,
                "active": len(containers),
                "containers": containers,
                "timestamp": time.time(),
            }

        except (
            OSError,
            RuntimeError,
            ValueError,
            subprocess.TimeoutExpired,
        ):

            CACHE = {
                "available": False,
                "active": None,
                "containers": [],
                "timestamp": time.time(),
            }

        CACHE_TIME = time.monotonic()

        return CACHE
