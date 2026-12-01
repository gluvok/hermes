"""packaging.py — Turns what a session collected into the package that is uploaded."""

from __future__ import annotations

import concurrent.futures
import logging
import time
from collections import Counter
from typing import Any

from src.core.session.state import SessionState
from src.core.telemetry import record_system_event, record_weighment_result
from src.integrations.anpr import get_highest_frequency_plate
from src.services.image_compressor import compress_image_bytes, crop_image_bytes

logger = logging.getLogger(__name__)


class Packaging(SessionState):
    def _finalize_session_package(self) -> dict[str, Any]:
        """Assembles final session dictionary data."""
        if self._fleet_snapshot_thread and self._fleet_snapshot_thread.is_alive():
            self._fleet_snapshot_thread.join(timeout=0.3)

        with self._lock:
            pending = self._pending_anpr_futures
            self._pending_anpr_futures = []

        # The upload starts now: drop the Argus requests still queued, give the ones mid-flight a moment.
        for future in pending:
            future.cancel()
        concurrent.futures.wait(pending, timeout=0.3)

        with self._lock:
            if self._anpr_plates:
                final_anpr_plate = get_highest_frequency_plate(self._anpr_plates)
            else:
                final_anpr_plate = "NO_PLATE_DETECTED"

            fleet_copy: dict[str, bytes | None] = dict(self._fleet_snapshots)
            for cam_idx, candidates in self._anpr_box_candidates.items():
                vehicle_box, frame_bytes = _select_anpr_box_candidate(candidates, final_anpr_plate)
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


def _select_anpr_box_candidate(
    candidates: list[tuple[str | None, tuple[int, int, int, int], bytes]],
    final_anpr_plate: str,
) -> tuple[tuple[int, int, int, int], bytes]:
    """Pick the latest candidate matching final_anpr_plate, or the latest one."""
    if final_anpr_plate != "NO_PLATE_DETECTED":
        for plate, vehicle_box, frame_bytes in reversed(candidates):
            if plate == final_anpr_plate:
                return vehicle_box, frame_bytes

    _plate, vehicle_box, frame_bytes = candidates[-1]
    return vehicle_box, frame_bytes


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
