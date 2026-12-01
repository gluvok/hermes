"""client.py — Sends JPEG frames to Argus (/recognize), one at a time or as a batch on the worker pool."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

import requests

from src.config import config
from src.config.constants import ANPR_SERVER_TIMEOUT
from src.integrations.anpr.parsing import parse_anpr_response

logger = logging.getLogger(__name__)


def resolve_anpr_endpoint(url: str | None = None) -> str:
    """Resolves ANPR server URL, replacing 0.0.0.0 with 127.0.0.1 and appending /recognize if omitted."""
    raw = (url or config.anpr_server_url or "http://127.0.0.1:8000/recognize").strip()
    raw = raw.replace("://0.0.0.0", "://127.0.0.1")
    raw = raw.rstrip("/")
    if not raw.endswith("/recognize"):
        raw = f"{raw}/recognize"
    return raw


type AnprRecordCallback = Callable[[str, int, str | None, str], Any]
type AnprBoxCallback = Callable[
    [str, int, str | None, str, tuple[int, int, int, int] | None, bytes], Any
]


def send_frame_to_anpr_server(
    image_bytes: bytes | None,
    server_url: str | None = None,
    timeout: float = ANPR_SERVER_TIMEOUT,
    session: requests.Session | None = None,
    meta_out: dict[str, Any] | None = None,
) -> tuple[str | None, str]:
    """Sends raw JPEG image bytes to the Argus ANPR FastAPI microservice (/recognize)."""
    if meta_out is not None:
        meta_out["vehicle_box"] = None

    if not image_bytes:
        logger.warning("[ANPR] Cannot send image to Argus: frame bytes empty/None.")
        return None, "EMPTY_IMAGE"

    target_url = resolve_anpr_endpoint(server_url)
    logger.info(
        f"[ANPR] POST image ({len(image_bytes)} bytes) -> {target_url}"
    )
    start_time = time.time()
    try:
        files = {"file": ("frame.jpg", image_bytes, "image/jpeg")}
        if session is not None:
            response = session.post(target_url, files=files, timeout=timeout)
        else:
            response = requests.post(target_url, files=files, timeout=timeout)
        elapsed_ms = (time.time() - start_time) * 1000.0
        return parse_anpr_response(response, elapsed_ms=elapsed_ms, meta_out=meta_out)
    except requests.exceptions.Timeout:
        logger.warning(f"[ANPR] Timeout ({timeout}s) contacting ANPR server at {target_url}")
        return None, "ANPR_TIMEOUT"
    except requests.exceptions.ConnectionError:
        logger.warning(f"[ANPR] Failed to connect to ANPR server at {target_url}. Is Argus running?")
        return None, "ANPR_CONNECTION_ERROR"
    except requests.RequestException as e:
        logger.error(f"[ANPR] Exception submitting frame to ANPR server ({target_url}): {e}")
        return None, "ANPR_REQUEST_ERROR"


def send_and_record_anpr_frame(
    session_id: str,
    cam_idx: int,
    image_bytes: bytes,
    server_url: str | None = None,
    callback: AnprRecordCallback | None = None,
    session: requests.Session | None = None,
    box_callback: AnprBoxCallback | None = None,
) -> tuple[str | None, str]:
    """Execute ANPR request for a single camera frame and invoke record callback."""
    logger.info(
        f"[ANPR] Camera {cam_idx}: Dispatching image ({len(image_bytes)} bytes) "
        f"for session {session_id} to Argus..."
    )
    t0 = time.time()
    meta_out: dict[str, Any] = {}
    try:
        plate, status_code = send_frame_to_anpr_server(
            image_bytes, server_url=server_url, session=session, meta_out=meta_out
        )
    except (requests.RequestException, OSError, ValueError, RuntimeError) as exc:
        logger.error(f"[ANPR] Worker error for session {session_id} cam {cam_idx}: {exc}")
        plate, status_code = None, "ANPR_WORKER_ERROR"

    elapsed_ms = (time.time() - t0) * 1000.0
    if plate:
        logger.info(
            f"[ANPR] Camera {cam_idx} (Session {session_id}): Plate detected: '{plate}' "
            f"(Status={status_code}, Elapsed={elapsed_ms:.1f}ms)"
        )
    else:
        logger.info(
            f"[ANPR] Camera {cam_idx} (Session {session_id}): No plate detected "
            f"(Status={status_code}, Elapsed={elapsed_ms:.1f}ms)"
        )

    if callback is not None:
        try:
            callback(session_id, cam_idx, plate, status_code)
        except (ValueError, KeyError, RuntimeError, TypeError) as exc:
            logger.error(f"[ANPR] Callback error for session {session_id}: {exc}")

    if box_callback is not None:
        try:
            box_callback(session_id, cam_idx, plate, status_code, meta_out.get("vehicle_box"), image_bytes)
        except (ValueError, KeyError, RuntimeError, TypeError) as exc:
            logger.error(f"[ANPR] Box callback error for session {session_id}: {exc}")

    return plate, status_code


def dispatch_anpr_batch(
    pool: ThreadPoolExecutor,
    session_id: str,
    batch: Sequence[tuple[int, bytes]],
    server_url: str | None = None,
    callback: AnprRecordCallback | None = None,
    session: requests.Session | None = None,
    box_callback: AnprBoxCallback | None = None,
) -> list[Future[tuple[str | None, str]]]:
    """Submit a batch of ANPR camera frames concurrently to the worker pool."""
    futures: list[Future[tuple[str | None, str]]] = []
    for cam_idx, img_bytes in batch:
        if not img_bytes:
            continue
        future = pool.submit(
            send_and_record_anpr_frame,
            session_id,
            cam_idx,
            img_bytes,
            server_url,
            callback,
            session,
            box_callback,
        )
        futures.append(future)
    return futures
