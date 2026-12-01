"""state.py — The phases of a session and the state every part of the manager shares."""

from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from enum import Enum

import requests


class SessionPhase(Enum):
    PHASE_IDLE = 0
    PHASE_STABILIZING = 1          # Weight active, 1s Multi-ANPR OCR running
    PHASE_POST_STABILITY = 2       # Weight stable, Full fleet cameras captured, +5s timer running
    PHASE_COMPLETED = 3            # Session finished & transmitted, awaiting weight return to 0


class SessionState:
    """Everything one weighment collects. A single lock guards all of it."""

    def __init__(self):
        self.phase = SessionPhase.PHASE_IDLE
        self.session_id: str | None = None
        self.stable_weight: float = 0.0

        self._anpr_plates: list[str] = []
        self._anpr_statuses: list[str] = []
        self._anpr_frame_buffers: dict[int, list[bytes]] = {}
        self._anpr_box_candidates: dict[
            int, list[tuple[str | None, tuple[int, int, int, int], bytes]]
        ] = {}
        self._fleet_snapshots: dict[str, bytes | None] = {}

        self._anpr_thread: threading.Thread | None = None
        self._fleet_snapshot_thread: threading.Thread | None = None
        self._stop_anpr_event = threading.Event()
        self._anpr_pool: ThreadPoolExecutor | None = None
        self._http_session: requests.Session | None = None
        self._pending_anpr_futures: list[Future[tuple[str | None, str]]] = []

        self._post_stability_start_time: float = 0.0
        self._lock = threading.Lock()
