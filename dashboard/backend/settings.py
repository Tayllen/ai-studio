from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DASHBOARD_ROOT = ROOT / "dashboard"

WORKSPACE_DIR = ROOT / "workspace"

MODEL_CONFIG = ROOT / "config/models_v3.json"

FRONTEND_DIST = DASHBOARD_ROOT / "frontend/dist"

DATA_ROOT = Path("/mnt/e/AI-Agent")

METRICS_DIR = DATA_ROOT / "metrics"

LOG_DIR = DATA_ROOT / "logs/dashboard"

ARTIFACT_DIR = DATA_ROOT / "artifacts"

HOST = "127.0.0.1"

PORT = 7979

APP_NAME = "AI Studio Control Center"

APP_VERSION = "1.0.0"

RESOURCE_INTERVAL = 2

MAX_HISTORY_POINTS = 300

from core.v4.system_config import load_config

_SYSTEM_CONFIG = load_config()

MAX_AGENT_WORKERS = _SYSTEM_CONFIG["MAX_WORKERS"]

CPU_BUDGET = _SYSTEM_CONFIG["TOTAL_CPU_BUDGET"]

MEMORY_BUDGET_MB = _SYSTEM_CONFIG["TOTAL_MEMORY_MB"]
