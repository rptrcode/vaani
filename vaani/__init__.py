"""ವಾಣಿ (Vaani): Always-on systemd background service & WebUI for Amazon Echo."""

from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config.json"
DEFAULT_DATA_DIR = REPO_ROOT / "data"
SERVICE_NAME = "vaani"
BRAND_NAME = "ವಾಣಿ (Vaani)"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8169

__version__ = "2.0.0"
