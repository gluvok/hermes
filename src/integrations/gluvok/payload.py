"""payload.py — What Hermes sends: the plate, the weight and the JPEG parts of one entry."""

from __future__ import annotations

import logging
from typing import Any

from src.config.constants import CLOUD_MAX_BODY_BYTES, CLOUD_MAX_IMAGES

logger = logging.getLogger(__name__)

_NO_PLATE_VALUES = ("UNKNOWN_PLATE", "UNKNOWN", "NONE", "NULL", "SUCCESS")


def normalize_plate(value: object) -> str:
    """Normalise a plate string; placeholder or empty values become NO_PLATE_DETECTED."""
    plate = str(value or "NO_PLATE_DETECTED").strip().upper()
    return "NO_PLATE_DETECTED" if not plate or plate in _NO_PLATE_VALUES else plate


def build_multipart_files(
    images: list[tuple[str, bytes]] | None,
    image_bytes: bytes | None,
    filename: str,
) -> tuple[list[tuple[str, tuple[str, bytes, str]]], bool]:
    # Inputs are already compressed by the session; send them as-is (no second lossy re-encode).
    valid_images: list[tuple[str, bytes]] = []
    if images:
        for fname, b in images:
            if b and isinstance(b, bytes) and len(b) > 0:
                valid_images.append((fname, b))

    if not valid_images and image_bytes and isinstance(image_bytes, bytes) and len(image_bytes) > 0:
        valid_images.append((filename, image_bytes))

    if len(valid_images) > CLOUD_MAX_IMAGES:
        logger.warning(f"[Gluvok API] {len(valid_images)} images; sending first {CLOUD_MAX_IMAGES}.")
        valid_images = valid_images[:CLOUD_MAX_IMAGES]

    counted = len(valid_images)
    while valid_images and sum(len(b) for _, b in valid_images) > CLOUD_MAX_BODY_BYTES:
        valid_images.pop()  # drop trailing images (aux cameras sort last) until the body fits janus's limit
    if len(valid_images) < counted:
        logger.warning(
            f"[Gluvok API] Images exceed {CLOUD_MAX_BODY_BYTES} bytes; sending {len(valid_images)} of {counted}."
        )

    if valid_images:
        files: list[tuple[str, tuple[str, bytes, str]]] = [
            ("file", (fn, b, "image/jpeg")) for fn, b in valid_images
        ]
        return files, True
    return [("file", (filename, b"", "image/jpeg"))], False


def package_to_entry(session_payload: dict[str, Any]) -> tuple[str, float, list[tuple[str, bytes]]]:
    """Extracts (plate, weight, images) from a session package; ANPR cameras sort first."""
    plate = normalize_plate(session_payload.get("anpr_plate"))
    weight = float(session_payload.get("weight", 0.0))

    images_to_send: list[tuple[str, bytes]] = []
    fleet_dict = session_payload.get("camera_snapshots", {})
    if isinstance(fleet_dict, dict):
        for cam_name in sorted(fleet_dict.keys()):
            b = fleet_dict[cam_name]
            if b and isinstance(b, bytes):
                images_to_send.append((f"truck_{cam_name}.jpg", b))
    return plate, weight, images_to_send
