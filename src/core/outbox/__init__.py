"""
outbox — Persistent Outbox for Weighments the Cloud Has Not Accepted
=======================================================================
A weighment whose upload failed for a reason the server may accept later (network error,
timeout, 408, 5xx, 429, 401/403, 404) is stored in SQLite with its Idempotency-Key. A drain thread
replays the oldest rows one by one, every OUTBOX_DRAIN_INTERVAL_S and as soon as Wi-Fi returns,
and deletes a row on 200/201. The LED is cyan while rows wait. janus
dedupes on (center, Idempotency-Key), so a replay of a row it already stored is harmless.
A 4xx the entry itself caused (a 400 that survives the plate/storage fallbacks, 413, 422...) can never
succeed: it is logged and dropped.

store.py is the SQLite queue, drain.py the thread that empties it.
"""

from __future__ import annotations

from src.core.outbox.drain import (
    drain_once,
    is_outbox_drain_running,
    start_outbox_drain,
    stop_outbox_drain,
    wake_outbox_drain,
)
from src.core.outbox.store import OutboxRow, enqueue, next_row, note_attempt, remove

__all__ = [
    "OutboxRow",
    "drain_once",
    "enqueue",
    "is_outbox_drain_running",
    "next_row",
    "note_attempt",
    "remove",
    "start_outbox_drain",
    "stop_outbox_drain",
    "wake_outbox_drain",
]
