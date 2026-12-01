"""
anpr — Argus ANPR Microservice REST Client
==========================================
Sends raw JPEG frames to the Argus ANPR endpoint (/recognize), parses plate results,
and computes consensus vehicle plate numbers via frequency counting.

client.py talks to Argus, parsing.py reads its replies, consensus.py votes on the plate.
"""

from __future__ import annotations

from src.integrations.anpr.client import (
    AnprBoxCallback,
    AnprRecordCallback,
    dispatch_anpr_batch,
    resolve_anpr_endpoint,
    send_and_record_anpr_frame,
    send_frame_to_anpr_server,
)
from src.integrations.anpr.consensus import get_highest_frequency_plate

__all__ = [
    "AnprBoxCallback",
    "AnprRecordCallback",
    "dispatch_anpr_batch",
    "get_highest_frequency_plate",
    "resolve_anpr_endpoint",
    "send_and_record_anpr_frame",
    "send_frame_to_anpr_server",
]
