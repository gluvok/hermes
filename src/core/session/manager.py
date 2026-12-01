"""manager.py — The session lifecycle: start, weight stabilized, package ready, reset."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

from src.config.constants import ANPR_WORKERS, POST_STABILITY_DURATION
from src.core.session.anpr_sampling import AnprSampling
from src.core.session.fleet_capture import FleetCapture
from src.core.session.packaging import Packaging
from src.core.session.state import SessionPhase

logger = logging.getLogger(__name__)


class WeighbridgeSessionManager(AnprSampling, FleetCapture, Packaging):
    def start_session(self):
        """Called when scale weight exceeds threshold (start of weighment session)."""
        with self._lock:
            if self.phase != SessionPhase.PHASE_IDLE:
                return

            if self._anpr_thread and self._anpr_thread.is_alive():
                self._stop_anpr_event.set()
                old_thread = self._anpr_thread
                self._anpr_thread = None
            else:
                old_thread = None

            if self._anpr_pool is not None:
                self._anpr_pool.shutdown(wait=False, cancel_futures=True)
            if self._http_session is not None:
                try:
                    self._http_session.close()
                except (OSError, RuntimeError):
                    pass

            self.session_id = f"SESS_{int(time.time())}_{uuid.uuid4().hex[:6]}"
            self.phase = SessionPhase.PHASE_STABILIZING
            self.stable_weight = 0.0
            self._anpr_plates.clear()
            self._anpr_statuses.clear()
            self._anpr_frame_buffers.clear()
            self._anpr_box_candidates.clear()
            self._fleet_snapshots.clear()
            self._stop_anpr_event = threading.Event()

            self._anpr_pool = ThreadPoolExecutor(
                max_workers=ANPR_WORKERS,
                thread_name_prefix=f"ANPR_{self.session_id}",
            )
            self._http_session = requests.Session()

            logger.info(f"[Session] Started new weighbridge session: {self.session_id}")

            current_session_id = self.session_id
            current_stop_event = self._stop_anpr_event

            self._anpr_thread = threading.Thread(
                target=self._anpr_loop,
                args=(current_session_id, current_stop_event),
                name=f"ANPRLoop_{self.session_id}",
                daemon=True,
            )
            self._anpr_thread.start()

        if old_thread and old_thread.is_alive():
            old_thread.join(timeout=0.3)

    def on_weight_stabilized(self, weight: float):
        """Called when scale stability machine confirms 10s weight stability."""
        with self._lock:
            if self.phase != SessionPhase.PHASE_STABILIZING:
                return

            self.phase = SessionPhase.PHASE_POST_STABILITY
            self.stable_weight = weight
            self._post_stability_start_time = time.time()
            logger.info(
                f"[Session {self.session_id}] Weight stabilized at {weight:.3f} kg. "
                f"Starting {POST_STABILITY_DURATION:.1f}s post-stabilization countdown..."
            )

        need_fleet_thread = False
        with self._lock:
            if not self._fleet_snapshots and (
                not self._fleet_snapshot_thread or not self._fleet_snapshot_thread.is_alive()
            ):
                need_fleet_thread = True
        if need_fleet_thread:
            self._fleet_snapshot_thread = threading.Thread(
                target=self._capture_all_cameras_in_background,
                name=f"FleetCapture_{self.session_id}",
                daemon=True,
            )
            self._fleet_snapshot_thread.start()

    def check_session_progress(self) -> dict[str, Any] | None:
        """Checks if post-stabilization timer expired. Finalizes session immediately without blocking."""
        with self._lock:
            if self.phase != SessionPhase.PHASE_POST_STABILITY:
                return None

            elapsed = time.time() - self._post_stability_start_time
            if elapsed < POST_STABILITY_DURATION:
                return None

            logger.info(
                f"[Session {self.session_id}] Post-stabilization {POST_STABILITY_DURATION:.1f}s completed. "
                "Finalizing session package immediately (stopping ANPR without blocking)..."
            )
            self.phase = SessionPhase.PHASE_COMPLETED
            self._stop_anpr_event.set()

        return self._finalize_session_package()

    def reset_session(self):
        """Resets session manager state when weight returns to zero (scale idle)."""
        with self._lock:
            if self.phase == SessionPhase.PHASE_IDLE:
                return

            logger.info(f"[Session {self.session_id}] Weight zeroed. Resetting session manager.")
            self._stop_anpr_event.set()
            old_anpr_thread = self._anpr_thread
            old_fleet_thread = self._fleet_snapshot_thread
            old_pool = self._anpr_pool
            old_http = self._http_session
            self._anpr_thread = None
            self._fleet_snapshot_thread = None
            self._anpr_pool = None
            self._http_session = None
            self._stop_anpr_event = threading.Event()
            self.phase = SessionPhase.PHASE_IDLE
            self.session_id = None
            self.stable_weight = 0.0
            self._anpr_frame_buffers.clear()
            self._anpr_box_candidates.clear()
            self._anpr_plates.clear()
            self._anpr_statuses.clear()
            self._fleet_snapshots.clear()

        if old_anpr_thread and old_anpr_thread.is_alive():
            old_anpr_thread.join(timeout=0.3)
        if old_fleet_thread and old_fleet_thread.is_alive():
            old_fleet_thread.join(timeout=0.3)
        if old_pool is not None:
            old_pool.shutdown(wait=False, cancel_futures=True)
        if old_http is not None:
            try:
                old_http.close()
            except (OSError, RuntimeError):
                pass


# Module-level singleton
session_manager = WeighbridgeSessionManager()
