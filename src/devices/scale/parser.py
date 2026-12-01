"""parser.py — Turns one raw indicator packet into a weight."""

from __future__ import annotations

import re


def extract_weight(buf: bytes) -> float | None:
    """Returns the weight in a packet, or None when it holds no number."""
    # 1. Primary indicator protocol check: 3-6 digits followed by MN (e.g. 26500MN)
    if m := re.search(rb"([0-9]{3,6})MN", buf):
        return float(int(m.group(1)))

    # 2. Fallback flexible numeric extraction (supports signed float/int e.g. +05000.5 or -12.5)
    if m_flex := re.search(r"([-+]?\d+(?:\.\d+)?)", buf.decode("utf-8", errors="ignore")):
        return float(m_flex.group(1))
    return None
