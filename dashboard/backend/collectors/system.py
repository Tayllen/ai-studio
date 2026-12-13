import shutil
import time
import threading

from pathlib import Path

import psutil


NETWORK_LOCK = threading.Lock()

LAST_NETWORK = None

LAST_NETWORK_TIME = None


def collect_network():

    global LAST_NETWORK
    global LAST_NETWORK_TIME

    with NETWORK_LOCK:

        now = time.monotonic()

        counters = psutil.net_io_counters()

        upload = None
        download = None

        if LAST_NETWORK is not None:

            elapsed = now - LAST_NETWORK_TIME

            if elapsed > 0:

                upload = max(
                    0,
                    counters.bytes_sent -
                    LAST_NETWORK.bytes_sent
                ) / elapsed

                download = max(
                    0,
                    counters.bytes_recv -
                    LAST_NETWORK.bytes_recv
                ) / elapsed

        LAST_NETWORK = counters
        LAST_NETWORK_TIME = now

        return {
            "upload_kbs": (
                round(upload / 1024, 2)
                if upload is not None else None
            ),
            "download_kbs": (
                round(download / 1024, 2)
                if download is not None else None
            ),
            "sent_mb": round(
                counters.bytes_sent / 1024**2, 2
            ),
            "received_mb": round(
                counters.bytes_recv / 1024**2, 2
            ),
        }


def collect_system():

    cores = psutil.cpu_percent(
        interval=0.2,
        percpu=True,
    )

    cpu = (
        round(sum(cores) / len(cores), 1)
        if cores else None
    )

    memory = psutil.virtual_memory()

    swap = psutil.swap_memory()

    disks = {}

    for name in ("C", "D", "E"):

        path = Path(f"/mnt/{name.lower()}")

        if not path.is_mount():

            disks[name] = {
                "mounted": False,
            }

            continue

        usage = shutil.disk_usage(path)

        free_gb = round(
            usage.free / 1024**3,
            2,
        )

        minimum = 15 if name == "C" else 30

        status = (
            "critical"
            if free_gb < minimum
            else "warning"
            if name == "C" and free_gb < 50
            else "healthy"
        )

        disks[name] = {
            "mounted": True,
            "total_gb": round(
                usage.total / 1024**3, 2
            ),
            "used_gb": round(
                usage.used / 1024**3, 2
            ),
            "free_gb": free_gb,
            "percent": round(
                usage.used / usage.total * 100, 1
            ),
            "status": status,
        }

    return {
        "timestamp": time.time(),

        "cpu": {
            "percent": cpu,
            "logical": psutil.cpu_count(),
            "physical": psutil.cpu_count(logical=False),
            "cores": cores,
            "load_average": list(psutil.getloadavg()),
        },

        "memory": {
            "percent": memory.percent,
            "total_gb": round(
                memory.total / 1024**3, 2
            ),
            "used_gb": round(
                (memory.total - memory.available)
                / 1024**3, 2
            ),
            "available_gb": round(
                memory.available / 1024**3, 2
            ),
            "cached_gb": round(
                getattr(memory, "cached", 0)
                / 1024**3, 2
            ),
        },

        "swap": {
            "percent": swap.percent,
            "total_gb": round(
                swap.total / 1024**3, 2
            ),
            "used_gb": round(
                swap.used / 1024**3, 2
            ),
        },

        "network": collect_network(),

        "disks": disks,

        "processes": len(psutil.pids()),

        "uptime_seconds": int(
            time.time() - psutil.boot_time()
        ),
    }
