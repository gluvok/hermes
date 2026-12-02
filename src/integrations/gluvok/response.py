"""response.py — What janus answered: telemetry for the reply and whether a replay could ever succeed."""

from __future__ import annotations

import logging

import requests

from src.core.telemetry import (
    record_cloud_auth,
    record_error_event,
    record_system_event,
)

logger = logging.getLogger(__name__)


def record_cloud_event(event_type: str, message: str, is_error: bool = False) -> None:
    """Safely logs system and error events to the core telemetry store."""
    if is_error:
        record_error_event(event_type, message)
        record_system_event("CLOUD", f"Upload error ({event_type}): {message}")
    else:
        record_system_event(event_type, message)


def _entry_id(body: object) -> str:
    """entry_id from janus's {"data": {"entry_id": ...}}; an accepted upload stays accepted whatever shape the JSON has."""
    data = body.get("data") if isinstance(body, dict) else None
    return str((data.get("entry_id") if isinstance(data, dict) else None) or "N/A")


def parse_cloud_response(
    response: requests.Response, safe_plate: str, weight: float
) -> tuple[bool, str | None, str | None, bool]:
    if response.status_code in (200, 201):
        entry_id = _entry_id(response.json() if response.content else {})
        record_cloud_auth(accepted=True)
        logger.info(f"[Gluvok API] Entry #{entry_id} created successfully (HTTP {response.status_code})")
        record_cloud_event("CLOUD", f"Entry #{entry_id} created: {safe_plate} @ {weight:.3f} kg")
        return True, entry_id, None, False

    err_msg = f"HTTP {response.status_code}: {response.text}"
    event_map = {
        401: "CLOUD_AUTH_FAILED",
        403: "CLOUD_AUTH_FORBIDDEN",
        400: "CLOUD_VALIDATION_ERROR",
        429: "CLOUD_RATE_LIMITED",
    }
    if response.status_code in (401, 403):
        record_cloud_auth(accepted=False)
    event_type = event_map.get(response.status_code, "CLOUD_UPLOAD_ERROR")
    record_cloud_event(event_type, err_msg, is_error=True)
    logger.error(f"[Gluvok API] POST /api/entries/automatic failed {err_msg}")
    return False, None, err_msg, False


# 401/403: a device-key problem a fixed key clears. 404: wrong GLUVOK_BASE_URL or the route is not deployed yet.
# 408/429: the server's own back-pressure. None of these may delete a weighment.
_RETRYABLE_4XX = ("HTTP 401", "HTTP 403", "HTTP 404", "HTTP 408", "HTTP 429")


def is_validation_rejection(err: str | None) -> bool:
    """True for a 4xx the entry itself caused (400 after the fallbacks, 413, 422...): replaying it can never succeed."""
    text = str(err or "")  # text built in parse_cloud_response
    return text.startswith("HTTP 4") and not text.startswith(_RETRYABLE_4XX)
