"""Central configuration. Everything can be overridden with environment variables."""
import json
import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)  # True when running as a PyInstaller .exe

# Read-only bundled files (static UI, zones.json)
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
# Writable folder (database lives here)
DATA_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent

DB_PATH = Path(os.environ.get("AIRGUARDIANS_DB", str(DATA_DIR / "airguardians.db")))
STATIC_DIR = RESOURCE_DIR / "static"
ZONES_FILE = Path(os.environ.get("AIRGUARDIANS_ZONES", str(RESOURCE_DIR / "zones.json")))

# Set AIRGUARDIANS_OFFLINE=1 to skip the internet and use the built-in synthetic feed.
OFFLINE = os.environ.get("AIRGUARDIANS_OFFLINE", "0") == "1"
LIVE_POLL_SECONDS = int(os.environ.get("AIRGUARDIANS_POLL_SECONDS", "600"))
HTTP_TIMEOUT = int(os.environ.get("AIRGUARDIANS_HTTP_TIMEOUT", "10"))

HEALTH_ADVISORY_RADIUS_KM = 2.0
FORECAST_HORIZONS = [1, 2, 3, 4, 5, 6]


def load_zones():
    with open(ZONES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data["city"], data["zones"]
