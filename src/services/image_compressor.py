"""image_compressor.py — High-clarity JPEG compression and vehicle-box cropping."""
from __future__ import annotations

import io
import math
from collections.abc import Sequence

from PIL import Image, ImageOps


def parse_box(raw_box: object) -> tuple[int, int, int, int] | None:
    """Validate [x1, y1, x2, y2] as 4 finite numbers, round to ints, and require non-empty area."""
    if raw_box is None or isinstance(raw_box, (str, bytes, bytearray)) or not isinstance(raw_box, Sequence):
        return None
    if len(raw_box) != 4:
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
            rgb = ImageOps.exif_transpose(img).convert("RGB")
        out = io.BytesIO()
        rgb.save(out, "JPEG", quality=quality, optimize=True)
        return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return image_bytes


def crop_image_bytes(
    image_bytes: bytes | None,
    box: Sequence[int | float] | None,
    quality: int = 85,
) -> bytes | None:
    """Crop image_bytes to [x1, y1, x2, y2] (clamped to bounds) and encode as JPEG."""
    if not image_bytes:
        return image_bytes
    parsed = parse_box(box)
    if parsed is None:
        return image_bytes

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            # Box coordinates refer to the EXIF-oriented frame.
            rgb = ImageOps.exif_transpose(img).convert("RGB")
        w, h = rgb.size
        x1, y1, x2, y2 = parsed
        x1 = max(0, min(w, x1))
        y1 = max(0, min(h, y1))
        x2 = max(0, min(w, x2))
        y2 = max(0, min(h, y2))

        if x2 <= x1 or y2 <= y1:
            return image_bytes

        out = io.BytesIO()
        rgb.crop((x1, y1, x2, y2)).save(out, "JPEG", quality=quality, optimize=True)
        return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        return image_bytes


__all__ = ["compress_image_bytes", "crop_image_bytes", "parse_box"]
