"""image_compressor.py — Square JPEG crops for upload, lossy-encoded exactly once."""
from __future__ import annotations

import io

from PIL import Image

type Box = tuple[int, int, int, int]


def _encode_jpeg(img: Image.Image, quality: int) -> bytes:
    """Encode an RGB image as an optimized JPEG."""
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()


def _fit(start: int, side: int, limit: int) -> int:
    """Shift a span of `side` px so it stays inside [0, limit], or covers all of it when it is longer."""
    lo, hi = sorted((0, limit - side))
    return max(lo, min(hi, start))


def square_box(box: Box | None, padding: int, w: int, h: int) -> Box:
    """The 1:1 region to crop from a w x h frame.

    With a box: side is the box's longer edge plus `padding` on every side, centred on the box and
    kept inside the frame where it fits. Where it does not, the square spills past the frame edge
    (Pillow fills that black), so the vehicle is never cut. Without a usable box: the centred
    min(w, h) square.
    """
    if box is not None:
        x1, y1, x2, y2 = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
        if x2 > x1 and y2 > y1:
            side = max(x2 - x1, y2 - y1) + 2 * max(0, padding)
            left = _fit((x1 + x2 - side) // 2, side, w)
            top = _fit((y1 + y2 - side) // 2, side, h)
            return left, top, left + side, top + side
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    return left, top, left + side, top + side


def square_crop_jpeg(
    image_bytes: bytes | None,
    box: Box | None = None,
    padding: int = 0,
    quality: int = 85,
) -> bytes | None:
    """Crop image_bytes to square_box(...) and encode it once as JPEG; no scaling.

    Returns image_bytes unchanged when it is empty or cannot be decoded.
    Boxes are in raw pixel space, so EXIF orientation is deliberately not applied.
    """
    if not image_bytes:
        return image_bytes
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            region = square_box(box, padding, *img.size)
            return _encode_jpeg(img.crop(region).convert("RGB"), quality)
    except (OSError, ValueError, Image.DecompressionBombError):
        return image_bytes
