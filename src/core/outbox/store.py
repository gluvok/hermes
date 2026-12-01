"""store.py — The SQLite queue: one row per weighment the cloud has not accepted, images alongside."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from dataclasses import dataclass

from src.config.constants import CLOUD_MAX_IMAGES, OUTBOX_MAX_ROWS
from src.config.store import get_config_db_path
from src.core.telemetry import (
    record_error_event,
    record_system_event,
    record_unsent_weighment,
    set_outbox_pending,
)

logger = logging.getLogger(__name__)

_OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS upload_outbox (
    idempotency_key TEXT PRIMARY KEY,
    plate TEXT NOT NULL,
    weight REAL NOT NULL,
    created_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS upload_outbox_images (
    idempotency_key TEXT NOT NULL REFERENCES upload_outbox(idempotency_key) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    filename TEXT NOT NULL,
    jpeg BLOB NOT NULL,
    PRIMARY KEY (idempotency_key, position)
);
"""

# Guards SQLite writes only. Never held across network I/O (drain releases it before each POST).
_db_lock = threading.Lock()


@dataclass(frozen=True)
class OutboxRow:
    key: str
    plate: str
    weight: float
    attempts: int
    images: list[tuple[str, bytes]]


@contextmanager
def _tx() -> Generator[sqlite3.Connection]:
    """One serialized transaction on a short-lived connection (commit on success, rollback on error)."""
    with _db_lock, closing(sqlite3.connect(get_config_db_path(), timeout=5.0)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(_OUTBOX_DDL)
        with conn:
            yield conn


def _publish_pending(conn: sqlite3.Connection) -> int:
    from src.devices import led_controller

    pending = conn.execute("SELECT COUNT(*) FROM upload_outbox").fetchone()[0]
    set_outbox_pending(pending)
    led_controller.set_pending(pending > 0)
    return pending


def publish_pending() -> None:
    """Surfaces the queue size, rows left by a previous run included, to telemetry and the LED."""
    with _tx() as conn:
        _publish_pending(conn)


def enqueue(key: str, plate: str, weight: float, images: list[tuple[str, bytes]]) -> bool:
    """Persists one weighment for retry. Returns False, loudly, when it could not be kept."""
    try:
        with _tx() as conn:
            full = _publish_pending(conn) >= OUTBOX_MAX_ROWS
            if not full:
                conn.execute(
                    "INSERT OR IGNORE INTO upload_outbox (idempotency_key, plate, weight, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (key, plate, weight, time.time()),
                )
                conn.executemany(
                    "INSERT OR IGNORE INTO upload_outbox_images (idempotency_key, position, filename, jpeg) "
                    "VALUES (?, ?, ?, ?)",
                    # the cloud takes at most CLOUD_MAX_IMAGES; keep only what a replay can send
                    [(key, pos, name, data) for pos, (name, data) in enumerate(images[:CLOUD_MAX_IMAGES])],
                )
                _publish_pending(conn)
    except sqlite3.Error:
        logger.exception(f"[Outbox] Could not persist weighment {key}; it is lost.")
        record_unsent_weighment()
        return False
    if full:
        message = f"Outbox full ({OUTBOX_MAX_ROWS} rows): weighment {key} ({plate}, {weight:.3f} kg) is lost."
        logger.critical(f"[Outbox] {message}")
        record_error_event("OUTBOX_FULL", message)
        record_system_event("OUTBOX_FULL", message)
        record_unsent_weighment()
        return False
    logger.warning(f"[Outbox] Queued weighment {key} ({plate}, {weight:.3f} kg) for retry.")
    return True


def next_row() -> OutboxRow | None:
    """Returns the oldest queued weighment with its images, or None when the outbox is empty."""
    with _tx() as conn:
        row = conn.execute(
            "SELECT idempotency_key, plate, weight, attempts FROM upload_outbox "
            "ORDER BY created_at, rowid LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        images = conn.execute(
            "SELECT filename, jpeg FROM upload_outbox_images WHERE idempotency_key = ? ORDER BY position",
            (row[0],),
        ).fetchall()
    return OutboxRow(row[0], row[1], row[2], row[3], [(name, bytes(data)) for name, data in images])


def remove(key: str) -> None:
    with _tx() as conn:
        conn.execute("DELETE FROM upload_outbox WHERE idempotency_key = ?", (key,))  # images cascade
        _publish_pending(conn)


def note_attempt(key: str) -> None:
    with _tx() as conn:
        conn.execute("UPDATE upload_outbox SET attempts = attempts + 1 WHERE idempotency_key = ?", (key,))
