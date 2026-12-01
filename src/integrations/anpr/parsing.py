"""parsing.py — Reads an Argus reply: the plate, a status code and the vehicle bounding box."""

from __future__ import annotations

import json
import logging
import math
from typing import Any

import requests

logger = logging.getLogger(__name__)


def _normalize_plate_value(plate_val: object) -> str | None:
    """Return a cleaned plate string, or None if the value is empty/N/A."""
    if not plate_val or not isinstance(plate_val, str):
        return None
    plate_clean = plate_val.strip().upper()
    if not plate_clean or plate_clean == "N/A":
        return None
    return plate_clean


def _plate_from_flat_keys(data: dict) -> tuple[str, str] | None:
    """Extract plate from flat JSON keys used by generic ANPR responses."""
    for key in ("plate", "number_plate", "plate_number", "text", "result"):
        plate_clean = _normalize_plate_value(data.get(key))
        if plate_clean:
            logger.info(f"[ANPR] Server returned plate: '{plate_clean}' (key='{key}')")
            return plate_clean, "SUCCESS"
    return None


def _parse_vehicle_box(raw_box: object) -> tuple[int, int, int, int] | None:
    """Validate and convert a raw [x1, y1, x2, y2] bounding box to ints, or return None."""
    if not isinstance(raw_box, (list, tuple)) or len(raw_box) != 4:
        return None
    coords: list[int] = []
    for val in raw_box:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        fval = float(val)
        if not math.isfinite(fval):
            return None
        coords.append(round(fval))
    x1, y1, x2, y2 = coords
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2, y2)


def _extract_plate_from_dict(
    data: dict, meta_out: dict[str, Any] | None = None
) -> tuple[str | None, str]:
    """
    Extract plate string and status code from Argus RecognitionResponse or flat JSON.

    Argus sorts the `results` array with the best candidate plate at index 0.
    Therefore, we only inspect results[0].
    If results is empty or results[0] contains no valid plate, returns (None, "NO_PLATE_DETECTED").
    """
    if "results" in data:
        results = data.get("results")
        if isinstance(results, list) and len(results) > 0:
            first = results[0]
            if isinstance(first, dict):
                if meta_out is not None:
                    meta_out["vehicle_box"] = _parse_vehicle_box(first.get("vehicle_box"))
                plate_clean = _normalize_plate_value(first.get("plate"))
                if plate_clean:
                    vtype = first.get("vehicle_type") or "vehicle"
                    conf = first.get("confidence")
                    conf_str = f", conf={conf:.4f}" if isinstance(conf, (int, float)) else ""
                    logger.info(f"[ANPR] Argus best plate: '{plate_clean}' ({vtype}{conf_str})")
                    return plate_clean, "SUCCESS"
        logger.info("[ANPR] Argus returned empty or unreadable results list.")
        return None, "NO_PLATE_DETECTED"

    # Fallback for generic/flat JSON endpoints: {"plate": "..."}
    if meta_out is not None:
        meta_out["vehicle_box"] = _parse_vehicle_box(data.get("vehicle_box"))
    from_flat = _plate_from_flat_keys(data)
    if from_flat is not None:
        return from_flat

    return None, "NO_PLATE_DETECTED"


def parse_anpr_response(
    response: requests.Response,
    elapsed_ms: float = 0.0,
    meta_out: dict[str, Any] | None = None,
) -> tuple[str | None, str]:
    """Parses HTTP response body from ANPR microservice."""
    raw_body = response.text.strip()
    latency_str = f" in {elapsed_ms:.1f}ms" if elapsed_ms > 0 else ""
    if response.status_code in (200, 201):
        try:
            data = response.json()
            formatted_json = json.dumps(data, indent=2)
            logger.info(
                f"[ANPR] [Argus Response] Status {response.status_code}{latency_str}:\n{formatted_json}"
            )
            if isinstance(data, dict):
                return _extract_plate_from_dict(data, meta_out=meta_out)
            elif isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict):
                return _extract_plate_from_dict(data[0], meta_out=meta_out)
            elif isinstance(data, str) and data.strip():
                return data.strip().upper(), "SUCCESS"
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
