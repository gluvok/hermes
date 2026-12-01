"""drain.py — The OutboxDrain thread: replays queued weighments oldest first, one at a time."""

from __future__ import annotations

import logging
import threading

from src.config.constants import OUTBOX_DRAIN_INTERVAL_S
from src.core.outbox.store import next_row, note_attempt, publish_pending, remove
from src.core.telemetry import record_unsent_weighment

logger = logging.getLogger(__name__)

# Guards the drain thread handle; the thread itself only reads its own stop Event.
# RLock: main.shutdown() calls stop_outbox_drain() from a signal handler on the thread that may hold it.
_state_lock = threading.RLock()
_drain_thread: threading.Thread | None = None
_drain_stop = threading.Event()
_drain_wake = threading.Event()  # cuts the wait between passes short


def drain_once(stop: threading.Event | None = None) -> None:
    """Replays the oldest rows until the outbox is empty or the cloud pushes back."""
    from src.integrations.gluvok import (
        is_validation_rejection,
        transmit_entry_multipart,
    )

    while (stop is None or not stop.is_set()) and (row := next_row()) is not None:
        ok, entry_id, err, _timed_out = transmit_entry_multipart(
            row.plate, row.weight, images=row.images, idempotency_key=row.key
        )
        if ok:
            remove(row.key)
            logger.info(f"[Outbox] Delivered weighment {row.key} (entry {entry_id}) after {row.attempts} retries.")
        elif is_validation_rejection(err):
            logger.error(f"[Outbox] Weighment {row.key} rejected by the cloud, dropping it: {err}")
            record_unsent_weighment()
            remove(row.key)
        else:
            # ponytail: head-of-line retry; a row failing with a retryable status blocks the queue until OUTBOX_MAX_ROWS shouts.
            note_attempt(row.key)
            logger.warning(f"[Outbox] Weighment {row.key} not delivered (attempt {row.attempts + 1}): {err}")
            return


def _drain_loop(stop: threading.Event) -> None:
    from src.core.stability import scale_state_machine

    while True:
        _drain_wake.clear()
        try:
            publish_pending()  # surface rows left by a previous run before the first pass
            if scale_state_machine.is_online:  # offline, a POST would only burn a timeout
                drain_once(stop)
        except Exception:
            logger.exception("[Outbox] drain pass failed; continuing")
        if stop.is_set():
            return
        _drain_wake.wait(OUTBOX_DRAIN_INTERVAL_S)


def start_outbox_drain() -> None:
    global _drain_thread, _drain_stop
    with _state_lock:
        if _drain_thread and _drain_thread.is_alive():
            return
        _drain_stop = threading.Event()  # fresh per start: a lingering old loop keeps its own, set, Event
        _drain_thread = threading.Thread(target=_drain_loop, args=(_drain_stop,), name="OutboxDrain", daemon=True)
        _drain_thread.start()


def stop_outbox_drain() -> None:
    global _drain_thread
    with _state_lock:
        thread, _drain_thread = _drain_thread, None
        _drain_stop.set()
        _drain_wake.set()
    if thread:
        thread.join(timeout=2.0)


def wake_outbox_drain() -> None:
    """Starts the next drain pass now instead of after OUTBOX_DRAIN_INTERVAL_S."""
    _drain_wake.set()


def is_outbox_drain_running() -> bool:
    with _state_lock:
        return bool(_drain_thread and _drain_thread.is_alive())
