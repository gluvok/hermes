"""parsing.py — Reads an Argus reply: the plate, a status code and the vehicle bounding box."""

from __future__ import annotations

import json
from typing import Any

import requests
from loguru import logger


def _normalize_plate_value(plate_val: object) -> str | None:
    """The plate, stripped and upper-cased, or None when there is none.

    Argus already returns plates this way. This is the one place Hermes checks it: the session, the
    vote and the upload use the value as it leaves here.
    """
    if not isinstance(plate_val, str):
        return None
    return plate_val.strip().upper() or None


def _parse_vehicle_box(raw_box: object) -> tuple[int, int, int, int] | None:
    """Argus's vehicle_box, four ints [x1, y1, x2, y2], as a tuple; None when it is missing or not that shape.

    Only the shape is checked here. Argus has ordered the corners and clamped them to the frame, and
    crop_box() handles a box that does not fit the frame Hermes holds.
    """
    if isinstance(raw_box, (list, tuple)) and len(raw_box) == 4 and all(type(v) is int for v in raw_box):
        x1, y1, x2, y2 = raw_box
        return x1, y1, x2, y2
    return None


def _extract_plate_from_dict(
    data: dict, meta_out: dict[str, Any] | None = None
) -> tuple[str | None, str]:
    """
    Extract plate string and status code from an Argus RecognitionResponse.

    Argus sorts the `results` array with the best candidate plate at index 0.
    Therefore, we only inspect results[0].
    If results is empty or results[0] contains no valid plate, returns (None, "NO_PLATE_DETECTED").
    """
    results = data.get("results")
    first = results[0] if isinstance(results, list) and results else None
    if isinstance(first, dict):
        if meta_out is not None:
            meta_out["vehicle_box"] = _parse_vehicle_box(first.get("vehicle_box"))
        plate_clean = _normalize_plate_value(first.get("plate"))
        if plate_clean:
            return plate_clean, "SUCCESS"
    return None, "NO_PLATE_DETECTED"


def parse_anpr_response(
    response: requests.Response,
    elapsed_ms: float = 0.0,
    meta_out: dict[str, Any] | None = None,
) -> tuple[str | None, str]:
    """Parses HTTP response body from ANPR microservice."""
    raw_body = response.text.strip()
    latency_str = f" in {elapsed_ms:.1f}ms" if elapsed_ms > 0 else ""
    if response.status_code == 200:
        try:
            data = response.json()
            formatted_json = json.dumps(data, indent=2)
            logger.info(
                f"[ANPR] [Argus Response] Status {response.status_code}{latency_str}:\n{formatted_json}"
            )
            if isinstance(data, dict):
                return _extract_plate_from_dict(data, meta_out=meta_out)
        except (ValueError, KeyError, json.JSONDecodeError, TypeError) as parse_err:
            logger.info(
                f"[ANPR] [Argus Response] Status {response.status_code}{latency_str}: {raw_body}"
            )
            logger.warning(f"[ANPR] Failed to parse server response as JSON: {parse_err}. Body: {raw_body}")
            return None, "ANPR_BAD_RESPONSE"
    else:
        logger.info(
            f"[ANPR] [Argus Response] Status {response.status_code}{latency_str}: {raw_body}"
        )

    error_code = f"ANPR_HTTP_{response.status_code}"
    logger.warning(f"[ANPR] Server POST status {response.status_code}: {raw_body[:120]}")
    return None, error_code
