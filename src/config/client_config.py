"""client_config.py — Bespoke client deployment configuration."""
from __future__ import annotations

# Compiled into the binary, not configurable via UI
ANPR_SERVER_URL: str = "http://127.0.0.1:8000/recognize"

# Baseline settings (overridable via Web UI, stored in SQLite)
MIN_WEIGHT: float = 200.0
SERIAL_PORT: str = "/dev/ttyAMA0"
SERIAL_BAUDRATE: int = 2400
STABILITY_DURATION: float = 10.0
STABILITY_TOLERANCE: float = 2.0
ANPR_CAMERA_URLS: list[str] = []
AUXILIARY_CAMERA_URLS: list[str] = []
ANPR_CROP_PADDING: int = 0  # px kept around the Argus vehicle box in the square upload crop

# Empty until set via Web UI (stored in SQLite); the password lives in the Wi-Fi vault
WIFI_SSID: str = ""
