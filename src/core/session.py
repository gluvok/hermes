"""
session.py — Weighbridge Session Lifecycle Orchestrator
======================================================
Manages weighbridge session lifecycle, Camera 1 ANPR capture loop thread,
auxiliary camera snapshots, 10-second post-stabilization timing, and data packaging.
"""

from __future__ import annotations

import concurrent.futures
import logging
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from enum import Enum
from typing import Any

import requests

from src.config import config
from src.config.constants import (
    ANPR_CAPTURE_INTERVAL,
    ANPR_MAX_IN_FLIGHT,
    ANPR_SERVER_TIMEOUT,
    ANPR_WORKERS,
    POST_STABILITY_DURATION,
)
from src.core.telemetry import record_system_event, record_weighment_result
from src.devices.camera import (
    capture_all_camera_snapshots,
    capture_anpr_snapshots,
    fetch_image_bytes,
)
from src.integrations.anpr import (
    dispatch_anpr_batch,
    get_highest_frequency_plate,
    send_frame_to_anpr_server,
)
from src.services.image_compressor import compress_image_bytes, crop_image_bytes

logger = logging.getLogger(__name__)

__all__ = [
    "SessionPhase",
    "WeighbridgeSessionManager",
    "fetch_image_bytes",
]



class SessionPhase(Enum):
    PHASE_IDLE = 0
    PHASE_STABILIZING = 1          # Weight active, 1s Multi-ANPR OCR running
    PHASE_POST_STABILITY = 2       # Weight stable, Full fleet cameras captured, +5s timer running
    PHASE_COMPLETED = 3            # Session finished & transmitted, awaiting weight return to 0


class WeighbridgeSessionManager:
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

            if image_bytes and _is_valid_vehicle_box(vehicle_box):
                assert vehicle_box is not None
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
        self, wait: bool = True
    ) -> list[Future[tuple[str | None, str]]]:
        """Fetch frames from ANPR cameras and dispatch asynchronously to Argus worker pool."""
        # ponytail: cap counts futures (one per camera) per Hermes process, including ones left over from a reset session; a shared Argus across several Hermes units needs a server-side queue limit.
        with self._lock:
            self._pending_anpr_futures = [f for f in self._pending_anpr_futures if not f.done()]
            in_flight = len(self._pending_anpr_futures)
        if in_flight >= ANPR_MAX_IN_FLIGHT:
            logger.debug(f"[ANPR] {in_flight} request(s) in flight, skipping capture tick.")
            return []

        snapshots = capture_anpr_snapshots()
        if not snapshots:
            logger.warning("[ANPR] No ANPR cameras available or configured.")
            return []

        batch_to_dispatch: list[tuple[int, bytes]] = []
        with self._lock:
            active_sid = self.session_id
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

        if not batch_to_dispatch or not active_sid:
            return []

        logger.info(
            f"[ANPR] [Session {active_sid}] Dispatching {len(batch_to_dispatch)} "
            f"camera frame(s) to Argus..."
        )

        if pool is None:
            for cam_idx, img_bytes in batch_to_dispatch:
                plate, status_code = send_frame_to_anpr_server(img_bytes)
                self.record_anpr_result(active_sid, cam_idx, plate, status_code)
            return []

        futures = dispatch_anpr_batch(
            pool,
            active_sid,
            batch_to_dispatch,
            server_url=getattr(config, "anpr_server_url", None),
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
        """Background thread executing paced multi-camera capture & async ANPR dispatch."""
        logger.info(f"[Session {session_id}] Multi-camera ANPR capture loop started.")
        while not stop_event.is_set():
            with self._lock:
                if self.session_id != session_id or self.phase == SessionPhase.PHASE_IDLE:
                    break

            loop_start = time.time()
            try:
                self._capture_and_record_anpr_sample(wait=False)
            except (requests.RequestException, OSError, ValueError, RuntimeError) as e:
                logger.error(f"[Session {session_id}] Exception in ANPR loop iteration: {e}")

            if stop_event.is_set():
                break
            with self._lock:
                if self.session_id != session_id or self.phase == SessionPhase.PHASE_IDLE:
                    break

            elapsed = time.time() - loop_start
            sleep_time = max(0.1, ANPR_CAPTURE_INTERVAL - elapsed)
            if stop_event.wait(timeout=sleep_time):
                break

        logger.info(f"[Session {session_id}] Multi-camera ANPR capture loop stopped.")

    def trigger_mid_stability_fleet_capture(self) -> None:
        """Trigger parallel fleet capture and background pre-compression halfway through stability."""
        with self._lock:
            if self.phase != SessionPhase.PHASE_STABILIZING:
                return
            if self._fleet_snapshot_thread and self._fleet_snapshot_thread.is_alive():
                return
            logger.info(
                f"[Session {self.session_id}] Mid-stability mark reached. "
                "Triggering all-camera snapshots and pre-compressing in background..."
            )
            self._fleet_snapshot_thread = threading.Thread(
                target=self._capture_all_cameras_in_background,
                name=f"FleetCapture_{self.session_id}",
                daemon=True,
            )
            self._fleet_snapshot_thread.start()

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

    def _finalize_session_package(self) -> dict[str, Any]:
        """Assembles final session dictionary data."""
        if self._fleet_snapshot_thread and self._fleet_snapshot_thread.is_alive():
            self._fleet_snapshot_thread.join(timeout=0.3)

        with self._lock:
            pending = list(self._pending_anpr_futures)

        if pending:
            concurrent.futures.wait(pending, timeout=0.3)

        with self._lock:
            if self._anpr_plates:
                final_anpr_plate = get_highest_frequency_plate(self._anpr_plates)
            else:
                final_anpr_plate = "NO_PLATE_DETECTED"

            fleet_copy: dict[str, bytes | None] = dict(self._fleet_snapshots)
            for cam_idx, candidates in self._anpr_box_candidates.items():
                chosen = _select_anpr_box_candidate(candidates, final_anpr_plate)
                if chosen is None:
                    continue
                vehicle_box, frame_bytes = chosen
                cropped = crop_image_bytes(frame_bytes, vehicle_box)
                if cropped:
                    fleet_copy[f"anpr_{cam_idx}"] = compress_image_bytes(cropped)

            for cam_idx, frames in self._anpr_frame_buffers.items():
                label = f"anpr_{cam_idx}"
                if not fleet_copy.get(label) and frames:
                    fleet_copy[label] = compress_image_bytes(frames[-1])

            total_samples = len(self._anpr_plates)
            total_frames = sum(len(f) for f in self._anpr_frame_buffers.values())
            status_counts = dict(Counter(self._anpr_statuses))

            package = {
                "session_id": self.session_id,
                "weight": round(self.stable_weight, 3),
                "anpr_plate": final_anpr_plate,
                "camera_snapshots": fleet_copy,
                "total_anpr_samples": total_samples,
                "total_anpr_frames": total_frames,
                "anpr_status_counts": status_counts,
                "timestamp": time.time(),
            }

            self._anpr_frame_buffers.clear()
            self._anpr_box_candidates.clear()
            self._fleet_snapshots.clear()

            logger.info(
                f"[Session {self.session_id}] Package finalized: "
                f"Plate='{final_anpr_plate}', Weight={self.stable_weight:.3f} kg, "
                f"Total Snapshots={len(fleet_copy)}"
            )
            is_err = bool(not self._anpr_plates)
            _record_session_telemetry(
                self.session_id, final_anpr_plate, self.stable_weight, is_err, status_counts
            )
            return package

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


def _is_valid_vehicle_box(box: Any) -> bool:
    """Return True if box is a 4-coordinate bounding box with positive area."""
    if box is None:
        return False
    try:
        if len(box) != 4:
            return False
        x1, y1, x2, y2 = box
        return x2 > x1 and y2 > y1
    except (TypeError, ValueError):
        return False


def _select_anpr_box_candidate(
    candidates: list[tuple[str | None, tuple[int, int, int, int], bytes]],
    final_anpr_plate: str,
) -> tuple[tuple[int, int, int, int], bytes] | None:
    """Pick the latest candidate matching final_anpr_plate, or latest with a valid box."""
    if final_anpr_plate != "NO_PLATE_DETECTED":
        for plate, vehicle_box, frame_bytes in reversed(candidates):
            normalized = (
                plate.strip().upper()
                if isinstance(plate, str) and plate.strip()
                else None
            )
            if (
                normalized == final_anpr_plate
                and frame_bytes
                and _is_valid_vehicle_box(vehicle_box)
            ):
                return vehicle_box, frame_bytes

    for _plate, vehicle_box, frame_bytes in reversed(candidates):
        if frame_bytes and _is_valid_vehicle_box(vehicle_box):
            return vehicle_box, frame_bytes
    return None


def _record_session_telemetry(
    session_id: str | None,
    plate: str,
    weight: float,
    is_error: bool,
    anpr_status_counts: dict[str, int],
) -> None:
    """Bridge completed session outcome to core telemetry store."""
    try:
        record_weighment_result(
            session_id=str(session_id),
            plate=plate,
            weight=weight,
            is_error=is_error,
            status_code=plate if is_error else "SUCCESS",
        )
        record_system_event(
            "WEIGHMENT",
            f"Session {session_id}: {weight:.3f} kg -> Plate: '{plate}'",
        )
        record_system_event(
            "ANPR",
            f"Session {session_id} statuses: {anpr_status_counts}",
        )
    except (ImportError, AttributeError, ValueError) as e:
        logger.debug(f"[Session] Error recording live telemetry: {e}")


# Module-level singleton
session_manager = WeighbridgeSessionManager()

__all__ = [
    "SessionPhase",
    "WeighbridgeSessionManager",
    "session_manager",
]
