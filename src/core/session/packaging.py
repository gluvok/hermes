"""packaging.py — Turns what a session collected into the package that is uploaded."""

from __future__ import annotations

import concurrent.futures
import logging
import time
from collections import Counter
from typing import Any

from src.core.session.state import BoxCandidate, SessionSnapshot, SessionState
from src.core.telemetry import record_system_event, record_weighment_result
from src.integrations.anpr import get_highest_frequency_plate
from src.services.image_compressor import compress_image_bytes, crop_image_bytes

logger = logging.getLogger(__name__)


class Packaging(SessionState):
    def _finalize_session_package(self, snap: SessionSnapshot | None = None) -> dict[str, Any]:
        """Assembles the upload package from the state frozen when the session completed."""
        if snap is None:
            with self._lock:
                snap = self._freeze()
        if snap.fleet_thread and snap.fleet_thread.is_alive():
            snap.fleet_thread.join(timeout=0.3)

        # The upload starts now: drop the Argus requests still queued, give the ones mid-flight a moment.
        for future in snap.pending:
            future.cancel()
        concurrent.futures.wait(snap.pending, timeout=0.3)

        with self._lock:
            plate = get_highest_frequency_plate(snap.plates) if snap.plates else "NO_PLATE_DETECTED"
            is_err = not snap.plates
            status_counts = dict(Counter(snap.statuses))
            package = {
                "session_id": snap.session_id,
                "weight": round(snap.weight, 3),
                "anpr_plate": plate,
                "camera_snapshots": _collect_images(snap, plate),
                "total_anpr_samples": len(snap.plates),
                "total_anpr_frames": sum(len(f) for f in snap.frame_buffers.values()),
                "anpr_status_counts": status_counts,
                "timestamp": time.time(),
            }
            snap.frame_buffers.clear()
            snap.box_candidates.clear()
            snap.fleet_snapshots.clear()

        logger.info(
            f"[Session {snap.session_id}] Package finalized: Plate='{plate}', "
            f"Weight={snap.weight:.3f} kg, Total Snapshots={len(package['camera_snapshots'])}"
        )
        _record_session_telemetry(snap.session_id, plate, snap.weight, is_err, status_counts)
        return package


def _collect_images(snap: SessionSnapshot, plate: str) -> dict[str, bytes | None]:
    """Fleet snapshots, with each ANPR camera's photo cropped to its vehicle box where Argus gave one."""
    images: dict[str, bytes | None] = dict(snap.fleet_snapshots)
    for cam_idx, candidates in snap.box_candidates.items():
        vehicle_box, frame_bytes = _select_anpr_box_candidate(candidates, plate)
        cropped = crop_image_bytes(frame_bytes, vehicle_box)
        if cropped:
            images[f"anpr_{cam_idx}"] = compress_image_bytes(cropped)

    for cam_idx, frames in snap.frame_buffers.items():
        label = f"anpr_{cam_idx}"
        if not images.get(label) and frames:
            images[label] = compress_image_bytes(frames[-1])
    return images


def _select_anpr_box_candidate(
    candidates: list[BoxCandidate],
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
    record_weighment_result(
        session_id=str(session_id),
        plate=plate,
        weight=weight,
        is_error=is_error,
        status_code=plate if is_error else "SUCCESS",
    )
    record_system_event("WEIGHMENT", f"Session {session_id}: {weight:.3f} kg -> Plate: '{plate}'")
    record_system_event("ANPR", f"Session {session_id} statuses: {anpr_status_counts}")
