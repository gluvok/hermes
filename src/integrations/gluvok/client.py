"""client.py — The HTTP call: POST /api/entries/automatic with retries and the plate/storage fallbacks."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any, Self

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from src.config import config
from src.config.constants import (
    CLOUD_POST_RETRIES,
    CLOUD_POST_TIMEOUT,
    CLOUD_RETRY_AFTER_MAX_S,
)
from src.integrations.gluvok.payload import (
    build_multipart_files,
    normalize_plate,
    package_to_entry,
)
from src.integrations.gluvok.response import parse_cloud_response, record_cloud_event

logger = logging.getLogger(__name__)

class _NotifyingRetry(Retry):
    """A Retry that calls on_retry each time another attempt is about to be made."""

    on_retry: Callable[[], None] | None = None

    def new(self, **kw: Any) -> Self:
        retry = super().new(**kw)
        retry.on_retry = self.on_retry
        return retry

    def increment(self, *args: Any, **kwargs: Any) -> Self:
        retry = super().increment(*args, **kwargs)  # raises once the retries are used up
        if self.on_retry is not None:
            self.on_retry()
        return retry


# POST is safe to retry: the Idempotency-Key makes janus return the original entry on replay.
# Sleeps 0 s, 4 s, 8 s between attempts, or Retry-After when the server sends one (429/503).
_RETRY = _NotifyingRetry(
    total=CLOUD_POST_RETRIES,
    backoff_factor=2,
    status_forcelist=(408, 429, 500, 502, 503, 504),
    allowed_methods=frozenset({"POST"}),
    respect_retry_after_header=True,
    retry_after_max=CLOUD_RETRY_AFTER_MAX_S,  # urllib3 clamps longer Retry-After values to this
    raise_on_status=False,  # hand the last response to parse_cloud_response
)


def _build_request(
    detected_vehicle_number: str,
    weight: float,
    images: list[tuple[str, bytes]] | None,
    image_bytes: bytes | None,
    filename: str,
    idempotency_key: str | None,
) -> tuple[dict[str, str], dict[str, str], list, bool]:
    """Returns (headers, form fields, multipart parts, has_images) for one entry."""
    # One key per weighment: fallbacks, retries and outbox replays reuse it, so janus never double-counts.
    headers = {"x-api-key": str(config.device_key), "Idempotency-Key": idempotency_key or str(uuid.uuid7())}
    data = {"weight": str(round(weight, 3))}
    safe_plate = normalize_plate(detected_vehicle_number)
    if safe_plate != "NO_PLATE_DETECTED":  # no plate: omit vehicle_number so janus stores null
        data["vehicle_number"] = safe_plate
    files, has_images = build_multipart_files(images, image_bytes, filename)
    return headers, data, files, has_images


def _post_with_fallbacks(
    http: requests.Session,
    headers: dict[str, str],
    data: dict[str, str],
    files: list,
    has_images: bool,
    filename: str,
) -> requests.Response:
    """POSTs the entry; re-posts without the plate, then without images, if janus rejects those."""
    entries_url = f"{config.gluvok_base_url}/api/entries/automatic"

    def post(form: dict[str, str], parts: list) -> requests.Response:
        return http.post(
            entries_url, headers=headers, data=form, files=parts,
            timeout=CLOUD_POST_TIMEOUT, allow_redirects=False,
        )

    response = post(data, files)
    # ponytail: matches janus's zod message text; switch to an error code if janus adds one.
    if (
        response.status_code == 400
        and "vehicle_number" in data
        and "vehicle registration" in response.text.lower()
    ):
        logger.warning(f"[Gluvok API] Plate '{data['vehicle_number']}' rejected; re-posting without vehicle_number.")
        data = {k: v for k, v in data.items() if k != "vehicle_number"}
        response = post(data, files)
    if response.status_code == 400 and has_images and "storage" in response.text.lower():
        logger.warning("[Gluvok API] Storage failed on remote server. Retrying without image payload...")
        response = post(data, [("images", (filename, b"", "image/jpeg"))])
    return response


def transmit_entry_multipart(
    detected_vehicle_number: str,
    weight: float,
    image_bytes: bytes | None = None,
    filename: str = "truck_001.jpg",
    images: list[tuple[str, bytes]] | None = None,
    idempotency_key: str | None = None,
    on_retry: Callable[[], None] | None = None,
) -> tuple[bool, str | None, str | None, bool]:
    """
    Submits vehicle weighment session to Gluvok API (/api/entries/automatic) matching the curl specification:
      curl -X POST "https://gluvok.vercel.app/api/entries/automatic" \\
        -H "x-api-key: $DEVICE_KEY" \\
        -H "Idempotency-Key: <uuidv7>" \\
        -F "vehicle_number=MH12AB1234" \\   (omitted when no plate was read: janus stores null)
        -F "weight=18540.5" \\
        -F "images=@/home/pi/captures/truck_anpr_1.jpg;type=image/jpeg" \\
        -F "images=@/home/pi/captures/truck_aux_2.jpg;type=image/jpeg" ...
    Pass idempotency_key (a UUIDv7 minted once per weighment) to replay a stored weighment safely;
    without one a fresh key is minted for this call.
    on_retry is called before each re-attempt (the cloud did not answer, or answered 408/429/5xx).
    """
    if not config.device_key:
        msg = "Device key (device_key) not configured."
        logger.warning(f"[Gluvok API] POST entry aborted: {msg}")
        record_cloud_event("CLOUD_AUTH_FAILED", msg, is_error=True)
        return False, None, msg, False

    safe_plate = normalize_plate(detected_vehicle_number)
    headers, data, files, has_images = _build_request(
        detected_vehicle_number, weight, images, image_bytes, filename, idempotency_key
    )
    logger.info(f"[Gluvok API] Transmitting multipart entry: Vehicle='{safe_plate}', Weight={weight:.3f} kg")

    try:
        # Per-upload session: the retrying adapter is not shared across upload threads.
        with requests.Session() as http:
            retry = _RETRY.new()
            retry.on_retry = on_retry
            http.mount("https://", HTTPAdapter(max_retries=retry))
            http.mount("http://", HTTPAdapter(max_retries=retry))
            response = _post_with_fallbacks(http, headers, data, files, has_images, filename)
            return parse_cloud_response(response, safe_plate, weight)

    except requests.exceptions.ReadTimeout as e:
        err_msg = f"ReadTimeout: {e}"
        logger.warning(f"[Gluvok API] Read timeout awaiting response from server: {err_msg}")
        record_cloud_event("CLOUD_UPLOAD_ERROR", err_msg, is_error=True)
        return False, None, err_msg, True

    except (requests.RequestException, OSError, ValueError) as e:
        err_msg = f"{type(e).__name__}: {e}"
        logger.error(f"[Gluvok API] Network exception during transmission: {err_msg}")
        record_cloud_event("CLOUD_UPLOAD_ERROR", err_msg, is_error=True)
        return False, None, err_msg, False


def post_to_cloud(
    session_payload: dict[str, Any],
    idempotency_key: str | None = None,
    on_retry: Callable[[], None] | None = None,
) -> tuple[bool, str | None, str | None, bool]:
    """
    Bridge function: transmits entry from session dictionary and updates telemetry.
    Preserved for direct callers; does NOT wipe session_payload on completion.
    """
    plate, weight, images_to_send = package_to_entry(session_payload)
    return transmit_entry_multipart(
        detected_vehicle_number=plate,
        weight=weight,
        images=images_to_send,
        idempotency_key=idempotency_key,
        on_retry=on_retry,
    )
