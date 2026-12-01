"""manager.py — Thread-safe configuration manager."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from decouple import config as env

from src.config import client_config as cc
from src.config.license import load_client_license
from src.config.runtime import RuntimeConfig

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


class ConfigManager:
    def __init__(self, db_path: str | None = None, lic_path: str = "data/client.lic") -> None:
        self.runtime = RuntimeConfig(db_path)
        self.license = load_client_license(lic_path) or {}
        self.gluvok_base_url = _gluvok_base_url(env("GLUVOK_BASE_URL", default="https://gluvok.vercel.app"))
        self.anpr_server_timeout = env("ANPR_SERVER_TIMEOUT", default=30.0, cast=float)
        self.offline_queue_enabled = env("HERMES_OFFLINE_QUEUE", default="") == "1"  # the SQLite outbox: weigh while Wi-Fi is down, replay failed uploads

    @property
    def center_id(self) -> int: return int(self.license.get("center_id", cc.CENTER_ID))
    @property
    def weight_threshold(self) -> float: return float(self.license.get("min_weight", cc.MIN_WEIGHT))
    @property
    def device_id(self) -> str | int: return self.license.get("device_id", cc.DEVICE_ID)
    @property
    def device_key(self) -> str: return env("DEVICE_KEY", default="") or str(self.license.get("device_key", cc.DEVICE_KEY))
    @property
    def anpr_server_url(self) -> str: return cc.ANPR_SERVER_URL

    @property
    def wifi_ssid(self) -> str: return str(self.runtime.get("wifi_ssid", cc.WIFI_SSID))
    @property
    def wifi_password(self) -> str: return str(self.runtime.get("wifi_password", cc.WIFI_PASSWORD))
    @property
    def serial_port(self) -> str: return str(self.runtime.get("serial_port", cc.SERIAL_PORT))
    @property
    def serial_baudrate(self) -> int: return int(self.runtime.get("serial_baudrate", cc.SERIAL_BAUDRATE))
    @property
    def stability_duration(self) -> float: return float(self.runtime.get("stability_duration", cc.STABILITY_DURATION))
    @property
    def stability_tolerance(self) -> float: return float(self.runtime.get("stability_tolerance", cc.STABILITY_TOLERANCE))
    @property
    def anpr_camera_urls(self) -> list[str]: return list(self.runtime.get("anpr_camera_urls", cc.ANPR_CAMERA_URLS))
    @property
    def anpr_camera_url(self) -> str: return self.anpr_camera_urls[0] if self.anpr_camera_urls else ""
    @property
    def auxiliary_camera_urls(self) -> list[str]: return list(self.runtime.get("auxiliary_camera_urls", cc.AUXILIARY_CAMERA_URLS))

    def update_system_config(self, **kwargs: Any) -> None: self.runtime.update_system(**kwargs)
    def update_wifi_credentials(self, s: str, p: str) -> None: self.runtime.update_wifi(s, p)
    def clear_wifi_credentials(self) -> None: self.runtime.clear_wifi()
