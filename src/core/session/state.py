"""state.py — The phases of a session and the state every part of the manager shares."""

from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum

import requests


class SessionPhase(Enum):
    PHASE_IDLE = 0
    PHASE_STABILIZING = 1          # Weight active, waiting for it to settle
    PHASE_POST_STABILITY = 2       # Weight stable, fleet captured, 1s ANPR OCR + 5s timer running
    PHASE_COMPLETED = 3            # Session finished & transmitted, awaiting weight return to 0


type BoxCandidate = tuple[str | None, tuple[int, int, int, int], bytes]


@dataclass
class SessionSnapshot:
    """A finished session's data, frozen the moment it completes.

    It holds the session's own collection objects, so a reset (the truck leaving) between
    completion and packaging cannot empty or replace what is about to be uploaded.
    """

    session_id: str | None
    weight: float
    plates: list[str]
    statuses: list[str]
    frame_buffers: dict[int, list[bytes]]
    box_candidates: dict[int, list[BoxCandidate]]
    fleet_snapshots: dict[str, bytes | None]
    pending: list[Future[tuple[str | None, str]]]
    fleet_thread: threading.Thread | None


class SessionState:
    """Everything one weighment collects. A single lock guards all of it."""

    def __init__(self):
        self.phase = SessionPhase.PHASE_IDLE
        self.session_id: str | None = None
        self.stable_weight: float = 0.0

        self._fresh_collections()

        self._anpr_thread: threading.Thread | None = None
        self._fleet_snapshot_thread: threading.Thread | None = None
        self._stop_anpr_event = threading.Event()
        self._anpr_pool: ThreadPoolExecutor | None = None
        self._http_session: requests.Session | None = None
        self._pending_anpr_futures: list[Future[tuple[str | None, str]]] = []

        self._post_stability_start_time: float = 0.0
        self._lock = threading.Lock()

    def _fresh_collections(self) -> None:
        """New objects, never .clear(): a SessionSnapshot may still hold the previous session's."""
        self._anpr_plates: list[str] = []
        self._anpr_statuses: list[str] = []
        self._anpr_frame_buffers: dict[int, list[bytes]] = {}
        self._anpr_box_candidates: dict[int, list[BoxCandidate]] = {}
        self._fleet_snapshots: dict[str, bytes | None] = {}

    def _freeze(self) -> SessionSnapshot:
        """Hands the current session's data to the packager. Call with the lock held."""
        snap = SessionSnapshot(
            session_id=self.session_id,
            weight=self.stable_weight,
            plates=self._anpr_plates,
            statuses=self._anpr_statuses,
            frame_buffers=self._anpr_frame_buffers,
            box_candidates=self._anpr_box_candidates,
            fleet_snapshots=self._fleet_snapshots,
            pending=self._pending_anpr_futures,
            fleet_thread=self._fleet_snapshot_thread,
        )
        self._pending_anpr_futures = []
        return snap
