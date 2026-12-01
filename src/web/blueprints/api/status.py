"""status.py — GET /api/status and the cached Argus health probe behind it."""

from __future__ import annotations

import threading
import time
from typing import Any

import requests
from flask import jsonify

from src.config import config
from src.config.constants import CLOUD_AUTH_ALERT_THRESHOLD
from src.core.telemetry import (
    get_cloud_auth_failures,
    get_error_counts,
    get_latest_weighment,
    get_outbox_pending,
    get_system_events,
    get_unsent_weighment_count,
)
from src.web.auth import extract_auth_token, validate_session_token
from src.web.blueprints.api.blueprint import api_bp


def _check_argus_online(anpr_url: str) -> bool:
    """Checks if Argus ANPR microservice is reachable via root or health endpoint."""
    base_url = anpr_url.replace("/recognize", "").rstrip("/") or "http://127.0.0.1:8000"
    try:
        r = requests.get(f"{base_url}/", timeout=1.5)
        if r.status_code == 200:
            return True
        r_health = requests.get(f"{base_url}/health", timeout=1.5)
        return r_health.status_code == 200
    except requests.RequestException:
        return False


_last_argus_check_time: float = float("-inf")
_last_argus_online_status: bool = False
_ARGUS_CACHE_TTL_S: float = 5.0
_argus_probe_lock = threading.Lock()


def _get_cached_argus_status(target_url: str) -> bool:
    """Cached Argus health (5s TTL). One thread probes; concurrent /api/status calls get the cached value."""
    global _last_argus_check_time, _last_argus_online_status
    if time.monotonic() - _last_argus_check_time < _ARGUS_CACHE_TTL_S or not _argus_probe_lock.acquire(blocking=False):
        return _last_argus_online_status
    try:
        if time.monotonic() - _last_argus_check_time < _ARGUS_CACHE_TTL_S:
            return _last_argus_online_status
        _last_argus_online_status = _check_argus_online(target_url)
        _last_argus_check_time = time.monotonic()
    finally:
        _argus_probe_lock.release()
    return _last_argus_online_status


@api_bp.route("/status", methods=["GET"])
def status():
    """Returns complete real-time operational telemetry snapshot."""
    from src.core.stability import get_current_weight, get_scale_state
    from src.devices.wifi import is_hotspot_active, is_wifi_connected
    from src.integrations.anpr import resolve_anpr_endpoint

    target_argus_url = resolve_anpr_endpoint(config.anpr_server_url)
    argus_online = _get_cached_argus_status(target_argus_url)

    body: dict[str, Any] = {
        "status": "healthy",
        "scale": {
            "state": get_scale_state().name,
            "current_weight": round(get_current_weight(), 3),
        },
        "argus": {
            "online": argus_online,
        },
        "cloud": {
            "configured": bool(config.device_key),
            "unsent_weighments": get_unsent_weighment_count(),
            "outbox_pending": get_outbox_pending(),
            "auth_failing": get_cloud_auth_failures() >= CLOUD_AUTH_ALERT_THRESHOLD,
        },
        "wifi": {
            "connected": is_wifi_connected(),
            "hotspot_active": is_hotspot_active(),
        },
    }
    # Anonymous viewers get health only; identifiers, config and event text need a session (#31).
    if validate_session_token(extract_auth_token()):
        body.update(
            cloud={**body["cloud"], "center_id": config.center_id},
            wifi={**body["wifi"], "ssid": config.wifi_ssid},
            config={
                "wifi_ssid": config.wifi_ssid,
                "center_id": config.center_id,
                "min_weight": config.weight_threshold,
                "serial_port": config.serial_port,
                "serial_baudrate": config.serial_baudrate,
                "stability_duration": config.stability_duration,
                "stability_tolerance": config.stability_tolerance,
            },
            latest_weighment=get_latest_weighment(),
            error_counts=get_error_counts(),
            events=get_system_events(),
        )
    return jsonify(body), 200
