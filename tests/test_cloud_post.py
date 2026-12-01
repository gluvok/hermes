from __future__ import annotations

import io
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

import requests
from PIL import Image

from src.config import ConfigManager, config
from src.config.constants import CLOUD_MAX_IMAGE_BYTES
from src.config.manager import _gluvok_base_url
from src.core.telemetry import get_error_counts, get_system_events, reset_telemetry
from src.integrations.gluvok import post_to_cloud, transmit_entry_multipart
from src.integrations.gluvok.client import _RETRY
from src.integrations.gluvok.payload import build_multipart_files


class TestCloudPost(unittest.TestCase):
    def setUp(self):
        reset_telemetry()
        for name, value in (("device_id", "test-device"), ("device_key", "test-device-key")):
            patcher = patch.object(ConfigManager, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        reset_telemetry()

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_success_201_preserves_payload(self, mock_post: Mock):
        mock_resp = Mock(status_code=201, content=b'{"data": {"entry_id": 99}}')
        mock_resp.json.return_value = {"data": {"entry_id": 99}}
        mock_post.return_value = mock_resp

        session = {
            "weight": 35200.0,
            "anpr_plate": "DL1CAB1234",
            "camera_snapshots": {"anpr_1": b"truck_img"},
        }
        post_to_cloud(session)

        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args.kwargs

        # 1. Verify janus ingest URL, x-api-key header and a UUIDv7 Idempotency-Key; no Basic auth
        self.assertEqual(mock_post.call_args.args[0], f"{config.gluvok_base_url}/api/entries/automatic")
        headers = call_kwargs["headers"]
        self.assertEqual(headers["x-api-key"], str(config.device_key))
        self.assertEqual(uuid.UUID(headers["Idempotency-Key"]).version, 7)
        self.assertNotIn("auth", call_kwargs)

        # 2. Verify form data: plate + weight only (center comes from the key)
        self.assertEqual(
            call_kwargs["data"], {"vehicle_number": "DL1CAB1234", "weight": "35200.0"}
        )

        # 3. Verify multipart file attachment
        files = call_kwargs["files"]
        self.assertIsNotNone(files)
        self.assertEqual(files[0][0], "images")
        self.assertEqual(files[0][1][1], b"truck_img")

        # 4. Verify session payload is NOT cleared
        self.assertGreater(len(session), 0)

        events = get_system_events()
        self.assertTrue(any("Entry #99 created" in ev["message"] for ev in events))

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_no_plate_omits_vehicle_number(self, mock_post: Mock):
        mock_resp = Mock(status_code=201, content=b'{"data": {"entry_id": 7}}')
        mock_resp.json.return_value = {"data": {"entry_id": 7}}
        mock_post.return_value = mock_resp

        post_to_cloud({"weight": 100.0, "anpr_plate": "NO_PLATE_DETECTED", "camera_snapshots": {}})

        self.assertEqual(mock_post.call_args.kwargs["data"], {"weight": "100.0"})

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_aborts_when_credentials_missing(self, mock_post: Mock):
        with patch.object(ConfigManager, "device_key", ""):
            session = {"weight": 1000.0, "anpr_plate": "MH12AB1234"}
            post_to_cloud(session)

        mock_post.assert_not_called()
        error_counts = get_error_counts()
        self.assertGreaterEqual(error_counts.get("CLOUD_AUTH_FAILED", 0), 1)

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_sends_with_device_key_only(self, mock_post: Mock):
        mock_post.return_value = Mock(status_code=201, content=b'{"data": {"entry_id": 5}}')
        mock_post.return_value.json.return_value = {"data": {"entry_id": 5}}
        with patch.object(ConfigManager, "device_id", ""):
            result = post_to_cloud({"weight": 1000.0, "anpr_plate": "MH12AB1234"})

        self.assertTrue(result[0])
        mock_post.assert_called_once()

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_401_unauthorized(self, mock_post: Mock):
        mock_resp = Mock(status_code=401, content=b"Unauthorized", text="Unauthorized")
        mock_post.return_value = mock_resp

        session = {"weight": 1000.0, "anpr_plate": "MH12AB1234"}
        post_to_cloud(session)

        error_counts = get_error_counts()
        self.assertGreaterEqual(error_counts.get("CLOUD_AUTH_FAILED", 0), 1)

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_403_forbidden(self, mock_post: Mock):
        mock_resp = Mock(status_code=403, content=b"Forbidden", text="Device deactivated")
        mock_post.return_value = mock_resp

        session = {"weight": 1000.0, "anpr_plate": "MH12AB1234"}
        post_to_cloud(session)

        error_counts = get_error_counts()
        self.assertGreaterEqual(error_counts.get("CLOUD_AUTH_FORBIDDEN", 0), 1)

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_400_bad_request(self, mock_post: Mock):
        mock_resp = Mock(status_code=400, content=b"Bad Request", text="Invalid weight")
        mock_post.return_value = mock_resp

        session = {"weight": -10.0, "anpr_plate": "MH12AB1234"}
        post_to_cloud(session)

        error_counts = get_error_counts()
        self.assertGreaterEqual(error_counts.get("CLOUD_VALIDATION_ERROR", 0), 1)

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_500_server_error(self, mock_post: Mock):
        mock_resp = Mock(status_code=500, content=b"Server Error", text="Internal Error")
        mock_post.return_value = mock_resp

        session = {"weight": 5000.0, "anpr_plate": "MH12AB1234"}
        post_to_cloud(session)

        error_counts = get_error_counts()
        self.assertGreaterEqual(error_counts.get("CLOUD_UPLOAD_ERROR", 0), 1)

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_network_exception(self, mock_post: Mock):
        mock_post.side_effect = requests.ConnectionError("Connection refused")

        session = {"weight": 5000.0, "anpr_plate": "MH12AB1234"}
        post_to_cloud(session)

        error_counts = get_error_counts()
        self.assertGreaterEqual(error_counts.get("CLOUD_UPLOAD_ERROR", 0), 1)

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_with_camera_snapshots(self, mock_post: Mock):
        mock_resp = Mock(status_code=201, content=b'{"data": {"entry_id": 105}}')
        mock_resp.json.return_value = {"data": {"entry_id": 105}}
        mock_post.return_value = mock_resp

        session = {
            "weight": 44100.0,
            "anpr_plate": "HR26DK8333",
            "camera_snapshots": {
                "anpr_1": b"front_img",
                "anpr_2": b"rear_img",
                "aux_1": b"cabin_img",
            },
        }
        post_to_cloud(session)

        mock_post.assert_called_once()
        files = mock_post.call_args.kwargs["files"]
        self.assertEqual(len(files), 3)
        filenames = [f[1][0] for f in files]
        self.assertEqual(filenames, ["truck_anpr_1.jpg", "truck_anpr_2.jpg", "truck_aux_1.jpg"])

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_storage_retry_uses_api_key_header(self, mock_post: Mock):
        storage_err = Mock(status_code=400, content=b"storage error", text="storage error")
        ok_resp = Mock(status_code=201, content=b'{"data": {"entry_id": 106}}')
        ok_resp.json.return_value = {"data": {"entry_id": 106}}
        mock_post.side_effect = [storage_err, ok_resp]

        post_to_cloud({
            "weight": 25000.0,
            "anpr_plate": "MH12AB1234",
            "camera_snapshots": {"anpr_1": b"truck_img"},
        })

        self.assertEqual(mock_post.call_count, 2)
        for call in mock_post.call_args_list:
            self.assertEqual(call.kwargs["headers"]["x-api-key"], str(config.device_key))
            self.assertNotIn("auth", call.kwargs)
        keys = {call.kwargs["headers"]["Idempotency-Key"] for call in mock_post.call_args_list}
        self.assertEqual(len(keys), 1)

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_caps_images_at_three(self, mock_post: Mock):
        mock_resp = Mock(status_code=201, content=b'{"data": {"entry_id": 107}}')
        mock_resp.json.return_value = {"data": {"entry_id": 107}}
        mock_post.return_value = mock_resp

        post_to_cloud({
            "weight": 44100.0,
            "anpr_plate": "HR26DK8333",
            "camera_snapshots": {
                "anpr_1": b"a",
                "anpr_2": b"b",
                "aux_1": b"c",
                "aux_2": b"d",
            },
        })

        files = mock_post.call_args.kwargs["files"]
        self.assertEqual(len(files), 3)
        filenames = [f[1][0] for f in files]
        self.assertEqual(filenames, ["truck_anpr_1.jpg", "truck_anpr_2.jpg", "truck_aux_1.jpg"])

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_invalid_plate_reposts_without_vehicle_number(self, mock_post: Mock):
        invalid = Mock(
            status_code=400,
            content=b"x",
            text='{"error":"Invalid Indian vehicle registration number format."}',
        )
        ok_resp = Mock(status_code=201, content=b'{"data": {"entry_id": 108}}')
        ok_resp.json.return_value = {"data": {"entry_id": 108}}
        mock_post.side_effect = [invalid, ok_resp]

        result = post_to_cloud({
            "weight": 25000.0,
            "anpr_plate": "MISREAD99",
            "camera_snapshots": {"anpr_1": b"truck_img"},
        })

        self.assertTrue(result[0])
        self.assertEqual(mock_post.call_count, 2)
        first, second = mock_post.call_args_list
        self.assertEqual(first.kwargs["data"]["vehicle_number"], "MISREAD99")
        self.assertNotIn("vehicle_number", second.kwargs["data"])
        self.assertEqual(second.kwargs["files"], first.kwargs["files"])
        self.assertEqual(
            second.kwargs["headers"]["Idempotency-Key"], first.kwargs["headers"]["Idempotency-Key"]
        )

    @patch("src.integrations.gluvok.client.requests.Session.post")
    def test_post_to_cloud_429_records_rate_limited(self, mock_post: Mock):
        mock_post.return_value = Mock(status_code=429, content=b"slow down", text="Too many requests")

        post_to_cloud({"weight": 1000.0, "anpr_plate": "MH12AB1234"})

        self.assertGreaterEqual(get_error_counts().get("CLOUD_RATE_LIMITED", 0), 1)

    def _serve(self, handler_fn) -> int:
        """Run a local HTTP server whose POST handler is handler_fn(request); return its port."""

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                handler_fn(self)

            def log_message(self, format, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def _serve_script(self, script: list[tuple[int, dict[str, str], bytes]]):
        """Serve scripted (status, headers, body) replies in order (the last repeats).

        Returns (base_url, seen) where seen collects each request's Idempotency-Key.
        """
        seen: list[str | None] = []

        def reply(h):
            status, headers, body = script[min(len(seen), len(script) - 1)]
            seen.append(h.headers.get("Idempotency-Key"))
            h.send_response(status)
            for name, value in {**headers, "Content-Length": str(len(body))}.items():
                h.send_header(name, value)
            h.end_headers()
            h.wfile.write(body)

        return f"http://127.0.0.1:{self._serve(reply)}", seen

    def test_transmit_does_not_forward_api_key_on_redirect(self):
        seen: list[str | None] = []

        def record_and_ok(h):
            seen.append(h.headers.get("x-api-key"))
            h.send_response(201)
            h.send_header("Content-Length", "0")
            h.end_headers()

        port_b = self._serve(record_and_ok)

        def redirect(h):
            h.send_response(307)
            h.send_header("Location", f"http://localhost:{port_b}/steal")
            h.send_header("Content-Length", "0")
            h.end_headers()

        port_a = self._serve(redirect)

        with patch("src.config.config.gluvok_base_url", f"http://127.0.0.1:{port_a}"):
            result = transmit_entry_multipart("MH12AB1234", 100.0)

        self.assertEqual(seen, [])
        self.assertFalse(result[0])

    def test_transmit_retries_503_with_same_idempotency_key(self):
        url, seen = self._serve_script([(503, {}, b"down"), (201, {}, b'{"data":{"entry_id":7}}')])

        with patch("src.config.config.gluvok_base_url", url):
            result = transmit_entry_multipart("MH12AB1234", 100.0)

        self.assertTrue(result[0])
        self.assertEqual(result[1], "7")
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(uuid.UUID(seen[0] or "").version, 7)

    def test_on_retry_fires_once_per_reattempt_and_not_when_giving_up(self):
        url, seen = self._serve_script([(503, {}, b"down")])
        retries: list[int] = []

        with (
            patch("src.config.config.gluvok_base_url", url),
            patch("urllib3.util.retry.time.sleep"),
        ):
            result = transmit_entry_multipart("MH12AB1234", 100.0, on_retry=lambda: retries.append(1))

        self.assertFalse(result[0])
        self.assertEqual(len(seen), 4)  # the first attempt and 3 retries
        self.assertEqual(len(retries), 3)

    def test_transmit_honours_429_retry_after(self):
        url, seen = self._serve_script(
            [(429, {"Retry-After": "0"}, b"slow down"), (201, {}, b'{"data":{"entry_id":8}}')]
        )

        with patch("src.config.config.gluvok_base_url", url):
            result = transmit_entry_multipart("MH12AB1234", 100.0)

        self.assertTrue(result[0])
        self.assertEqual(len(seen), 2)

    def test_retry_after_is_capped_at_sixty_seconds(self):
        self.assertEqual(_RETRY.parse_retry_after("3600"), 60)
        self.assertEqual(_RETRY.parse_retry_after("5"), 5)

    def test_base_url_must_be_https_unless_loopback(self):
        self.assertEqual(_gluvok_base_url("https://gluvok.vercel.app/"), "https://gluvok.vercel.app")
        for ok in ("http://127.0.0.1:8000", "http://localhost:3000", "http://[::1]:3000", "https://localhost"):
            self.assertEqual(_gluvok_base_url(ok), ok)
        for bad in ("http://gluvok.vercel.app", "http://10.0.0.5", "ftp://127.0.0.1", "gluvok.vercel.app", ""):
            with self.assertRaises(ValueError, msg=bad):
                _gluvok_base_url(bad)

    def test_transmit_does_not_retry_400(self):
        url, seen = self._serve_script([(400, {}, b"bad weight")])

        with patch("src.config.config.gluvok_base_url", url):
            result = transmit_entry_multipart("MH12AB1234", 100.0)

        self.assertFalse(result[0])
        self.assertEqual(len(seen), 1)

    def test_build_multipart_files_drops_images_over_the_per_photo_limit(self):
        images = [("a.jpg", b"x" * CLOUD_MAX_IMAGE_BYTES), ("b.jpg", b"x" * (CLOUD_MAX_IMAGE_BYTES + 1)), ("c.jpg", b"x")]

        files, has_images = build_multipart_files(images, None, "f.jpg")
        self.assertTrue(has_images)
        self.assertEqual([part[1][0] for part in files], ["a.jpg", "c.jpg"])

        files, has_images = build_multipart_files([("big.jpg", b"x" * (CLOUD_MAX_IMAGE_BYTES + 1))], None, "f.jpg")
        self.assertFalse(has_images)  # nothing fits: the empty-part fallback still creates the entry
        self.assertEqual(files, [("images", ("f.jpg", b"", "image/jpeg"))])

    def test_build_multipart_files_passes_bytes_through_untouched(self):
        # Snapshots are already compressed by the session; re-encoding is lossy and wastes Pi CPU.
        buf = io.BytesIO()
        Image.effect_noise((64, 64), 64).convert("RGB").save(buf, "JPEG", quality=95)
        jpeg = buf.getvalue()

        files, has_images = build_multipart_files([("a.jpg", jpeg)], None, "f.jpg")
        self.assertTrue(has_images)
        self.assertEqual(files, [("images", ("a.jpg", jpeg, "image/jpeg"))])

        files, has_images = build_multipart_files(None, jpeg, "f.jpg")
        self.assertTrue(has_images)
        self.assertEqual(files, [("images", ("f.jpg", jpeg, "image/jpeg"))])


if __name__ == "__main__":
    unittest.main()
