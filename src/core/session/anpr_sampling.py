"""anpr_sampling.py — Once the weight locks: grab ANPR frames once a second for 5 s and collect Argus readings."""

from __future__ import annotations

import concurrent.futures
import logging
import threading
import time
from concurrent.futures import Future

import requests

from src.config import config
from src.config.constants import (
    ANPR_CAPTURE_INTERVAL,
    ANPR_SERVER_TIMEOUT,
    POST_STABILITY_DURATION,
)
from src.core.session.state import SessionPhase, SessionState
from src.devices.camera import capture_anpr_snapshots
from src.integrations.anpr import dispatch_anpr_batch

logger = logging.getLogger(__name__)


class AnprSampling(SessionState):
    def record_anpr_result(
        self,
        session_id: str,
        cam_idx: int,
        plate: str | None,
        status_code: str,
    ) -> bool:
        """Record candidate plate from async worker if session still matches active truck."""
        with self._lock:
            if self.session_id != session_id or self.phase == SessionPhase.PHASE_IDLE:
                logger.debug(
                    f"[ANPR] Stale response discarded for session {session_id} "
                    f"(active: {self.session_id})"
                )
                return False

            if plate:
                self._anpr_plates.append(plate)
            self._anpr_statuses.append(status_code)
            sample_count = len(self._anpr_plates)

        if plate:
            logger.info(
                f"[ANPR] Camera {cam_idx} -> Argus response: Plate='{plate}' "
                f"(Status={status_code}, Valid plates collected: {sample_count})"
            )
        else:
            logger.info(
                f"[ANPR] Camera {cam_idx} -> Argus response: No plate detected (Status={status_code})"
            )
        return True

    def record_anpr_detection(
        self,
        session_id: str,
        cam_idx: int,
        plate: str | None,
        status_code: str,
        vehicle_box: tuple[int, int, int, int] | None,
        image_bytes: bytes,
    ) -> bool:
        """Record a camera frame and its Argus vehicle bounding box for active session."""
        with self._lock:
            if self.session_id != session_id or self.phase == SessionPhase.PHASE_IDLE:
                logger.debug(
                    f"[ANPR] Stale detection discarded for session {session_id} "
                    f"(active: {self.session_id})"
                )
                return False

            if image_bytes and vehicle_box is not None:
                normalized_plate = (
                    plate.strip().upper()
                    if isinstance(plate, str) and plate.strip()
                    else None
                )
                candidates = self._anpr_box_candidates.setdefault(cam_idx, [])
                if len(candidates) >= 5:
                    candidates.pop(0)
                candidates.append((normalized_plate, vehicle_box, image_bytes))
                logger.debug(
                    f"[ANPR] Camera {cam_idx} recorded vehicle_box={vehicle_box} "
                    f"(plate={normalized_plate!r}, status={status_code})"
                )
        return True

    def _capture_and_record_anpr_sample(
        self, wait: bool = True, session_id: str | None = None
    ) -> list[Future[tuple[str | None, str]]]:
        """Fetch frames from ANPR cameras and dispatch asynchronously to Argus worker pool.

        Pass the session_id the frames are for: if the truck left while the cameras were answering,
        they are dropped instead of being read into the next truck's session.
        """
        snapshots = capture_anpr_snapshots()
        if not snapshots:
            logger.warning("[ANPR] No ANPR cameras available or configured.")
            return []

        batch_to_dispatch: list[tuple[int, bytes]] = []
        with self._lock:
            active_sid = self.session_id
            if session_id is not None and active_sid != session_id:
                return []
            pool = self._anpr_pool
            http_sess = self._http_session

        for cam_idx, _cam_url, img_bytes in snapshots:
            if not img_bytes:
                logger.warning(f"[ANPR] Camera {cam_idx} frame capture failed")
                continue

            with self._lock:
                buf = self._anpr_frame_buffers.setdefault(cam_idx, [])
                if len(buf) >= 5:
                    buf.pop(0)
                buf.append(img_bytes)

            batch_to_dispatch.append((cam_idx, img_bytes))

        if not batch_to_dispatch or not active_sid or pool is None:
            return []

        logger.info(
            f"[ANPR] [Session {active_sid}] Dispatching {len(batch_to_dispatch)} "
            f"camera frame(s) to Argus..."
        )

        futures = dispatch_anpr_batch(
            pool,
            active_sid,
            batch_to_dispatch,
            server_url=config.anpr_server_url,
            callback=self.record_anpr_result,
            box_callback=self.record_anpr_detection,
            session=http_sess,
        )

        with self._lock:
            self._pending_anpr_futures.extend(futures)

        if wait and futures:
            concurrent.futures.wait(futures, timeout=ANPR_SERVER_TIMEOUT)

        return futures

    def _anpr_loop(self, session_id: str, stop_event: threading.Event):
        """Capture at 0 s, 1 s, ... up to POST_STABILITY_DURATION after the weight locks; Argus requests queue on the pool."""
        logger.info(f"[Session {session_id}] Multi-camera ANPR capture loop started.")
        start = time.monotonic()
        for tick in range(int(POST_STABILITY_DURATION / ANPR_CAPTURE_INTERVAL) + 1):
            if stop_event.wait(timeout=max(0.0, start + tick * ANPR_CAPTURE_INTERVAL - time.monotonic())):
                break
            with self._lock:
                if self.session_id != session_id or self.phase != SessionPhase.PHASE_POST_STABILITY:
                    break
            try:
                self._capture_and_record_anpr_sample(wait=False, session_id=session_id)
            except (requests.RequestException, OSError, ValueError, RuntimeError) as e:
                logger.error(f"[Session {session_id}] Exception in ANPR loop iteration: {e}")

        logger.info(f"[Session {session_id}] Multi-camera ANPR capture loop stopped.")
