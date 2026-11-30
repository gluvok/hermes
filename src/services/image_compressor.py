"""image_compressor.py — High-clarity JPEG compression for fleet camera captures."""
from __future__ import annotations

import io
import math
from collections.abc import Sequence

from PIL import Image, ImageOps


def _encode_jpeg(img: Image.Image, quality: int) -> bytes:
    """Encode an RGB image as an optimized JPEG."""
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()


def _parse_box(box: Sequence[int | float] | None) -> tuple[int, int, int, int] | None:
    """Validate box as 4 finite numbers [x1, y1, x2, y2] and round to ints."""
    if box is None or isinstance(box, (str, bytes, bytearray)) or not isinstance(box, Sequence):
        return None
    if len(box) != 4:
        return None
    coords: list[int] = []
    for val in box:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        fval = float(val)
        if not math.isfinite(fval):
            return None
        coords.append(round(fval))
    return coords[0], coords[1], coords[2], coords[3]


def compress_image_bytes(
    image_bytes: bytes | None,
    max_dim: int = 1920,
    quality: int = 75,
) -> bytes | None:
    """Downscale to max_dim if larger and compress as high-clarity JPEG."""
    if not image_bytes:
        return None
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            # reducing_gap=1.0 lets libjpeg-turbo DCT-downscale (draft) before LANCZOS; no-op if already small
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS, reducing_gap=1.0)
            rgb = ImageOps.exif_transpose(img).convert("RGB")  # honour EXIF orientation, as cv2.IMREAD_COLOR did
        return _encode_jpeg(rgb, quality)
    except (OSError, ValueError, Image.DecompressionBombError):
        return image_bytes


def crop_image_bytes(
    image_bytes: bytes | None,
    box: Sequence[int | float] | None,
    quality: int = 85,
) -> bytes | None:
    """Crop image_bytes to [x1, y1, x2, y2] (clamped to bounds) and encode as JPEG.

    Returns image_bytes unchanged when the box is missing, invalid or empty after clamping.
    Boxes are in raw pixel space, so EXIF orientation is deliberately not applied first.
    """
    if not image_bytes:
        return image_bytes
    parsed = _parse_box(box)
    if parsed is None:
        return image_bytes

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            w, h = img.size
            x1, y1, x2, y2 = parsed
            x1, x2 = max(0, min(w, x1)), max(0, min(w, x2))
            y1, y2 = max(0, min(h, y1)), max(0, min(h, y2))
            if x2 <= x1 or y2 <= y1:
                return image_bytes
            return _encode_jpeg(img.crop((x1, y1, x2, y2)).convert("RGB"), quality)
    except (OSError, ValueError, Image.DecompressionBombError):
        return image_bytes
