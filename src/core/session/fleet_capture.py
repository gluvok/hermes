"""fleet_capture.py — One snapshot from every camera, taken and compressed on a background thread."""

from __future__ import annotations

import logging
import threading

import requests

from src.core.session.state import SessionPhase, SessionState
from src.devices.camera import capture_all_camera_snapshots
from src.services.image_compressor import compress_image_bytes

logger = logging.getLogger(__name__)


class FleetCapture(SessionState):
    def trigger_mid_stability_fleet_capture(self) -> None:
        """Trigger parallel fleet capture and background pre-compression halfway through stability."""
        with self._lock:
            if self.phase != SessionPhase.PHASE_STABILIZING:
                return
            logger.info(
                f"[Session {self.session_id}] Mid-stability mark reached. "
                "Triggering all-camera snapshots and pre-compressing in background..."
            )
            self._start_fleet_capture()

    def _start_fleet_capture(self) -> None:
        """Starts the fleet-capture thread unless one is already running. Call with the lock held."""
        if self._fleet_snapshot_thread and self._fleet_snapshot_thread.is_alive():
            return
        self._fleet_snapshot_thread = threading.Thread(
            target=self._capture_all_cameras_in_background,
            name=f"FleetCapture_{self.session_id}",
            daemon=True,
        )
        self._fleet_snapshot_thread.start()

    def _capture_all_cameras_in_background(self) -> None:
        """Background worker to fetch full-fleet snapshots and pre-compress them in RAM."""
        try:
            snapshots = capture_all_camera_snapshots()
            compressed: dict[str, bytes | None] = {}
            for label, img_bytes in snapshots.items():
                compressed[label] = compress_image_bytes(img_bytes) if img_bytes else None
            with self._lock:
                if self.phase in (
                    SessionPhase.PHASE_STABILIZING,
                    SessionPhase.PHASE_POST_STABILITY,
                    SessionPhase.PHASE_COMPLETED,
                ):
                    self._fleet_snapshots = compressed
                    logger.info(
                        f"[Session {self.session_id}] {len(compressed)} fleet snapshots "
                        "captured and compressed in RAM."
                    )
        except (requests.RequestException, OSError, ValueError, RuntimeError) as e:
            logger.error(f"[Session {self.session_id}] Error capturing full-fleet cameras: {e}")
