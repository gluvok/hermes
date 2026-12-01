"""constants.py — Centralized System & Hardware Constants."""
from __future__ import annotations

from urllib.parse import urlsplit

from decouple import config as env

INTER_CHAR_TIMEOUT_S = 0.3
MAX_BUFFER_LEN = 256
SCALE_TIMEOUT = 0.05
DEFAULT_SERIAL_PORT = "/dev/ttyAMA0"

STABILITY_TOLERANCE = 2.0
STABILITY_DURATION = 10.0

ANPR_CAPTURE_INTERVAL = 1.0
POST_STABILITY_DURATION = 5.0
CAMERA_TIMEOUT = 3.0
ANPR_SERVER_TIMEOUT = env("ANPR_SERVER_TIMEOUT", default=30.0, cast=float)
ANPR_MAX_IN_FLIGHT = 2
ANPR_WORKERS = 2
MAX_PARALLEL_CAMERA_WORKERS = 4

_LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


def _gluvok_base_url(raw: str) -> str:
    """Every upload carries the device key, so refuse plain http unless it never leaves this machine."""
    url = raw.rstrip("/")
    parts = urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS):
        raise ValueError(
            f"GLUVOK_BASE_URL must be https (http only for loopback); "
            f"got scheme {parts.scheme!r}, host {parts.hostname!r}."
        )
    return url


GLUVOK_BASE_URL = _gluvok_base_url(env("GLUVOK_BASE_URL", default="https://gluvok.vercel.app"))
CLOUD_POST_TIMEOUT = 20.0
CLOUD_POST_RETRIES = 3  # retries after the first attempt
CLOUD_RETRY_AFTER_MAX_S = 60  # janus sends <=60 s; never park an upload thread longer for a stray proxy
CLOUD_MAX_IMAGES = 3  # janus ingest rejects more than 3 file parts
CLOUD_MAX_BODY_BYTES = 4_000_000  # janus rejects bodies over 4 MB; images are the only large part
CLOUD_AUTH_ALERT_THRESHOLD = 3  # consecutive 401/403 replies before /api/status flags auth_failing
OUTBOX_MAX_ROWS = 500  # ~250 KB per weighment: bounds the outbox near 125 MB of SD card
OUTBOX_DRAIN_INTERVAL_S = 30.0
OFFLINE_QUEUE_ENABLED = env("HERMES_OFFLINE_QUEUE", default="") == "1"  # the SQLite outbox: weigh while Wi-Fi is down, replay failed uploads
DEFAULT_CENTER_ID = 1

DEFAULT_DB_PATH = "data/hermes.db"

DEFAULT_LED_PIN_RED = 17
DEFAULT_LED_PIN_GREEN = 27
DEFAULT_LED_PIN_BLUE = 22
DEFAULT_LED_ACTIVE_HIGH = False
LED_CLOUD_SUCCESS_DURATION = 10.0
