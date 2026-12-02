from __future__ import annotations

import base64
import json
import re
import unittest
from unittest.mock import patch
from urllib.parse import quote

from src.config import config
from src.core import wifi_vault
from src.core.telemetry import reset_telemetry
from src.web import auth
from src.web.app import create_app
from src.web.auth import reset_auth_state
from src.web.server import FallbackWebServer


class TestFlaskDiagnosticsApp(unittest.TestCase):
    def setUp(self):
        reset_telemetry()
        reset_auth_state()
        import sqlite3

        from src.config.store import get_config_db_path
        with sqlite3.connect(get_config_db_path()) as conn:
            conn.execute("DELETE FROM runtime_config;")
        config.runtime.reload()
        self.app = create_app({"TESTING": True})
        self.client = self.app.test_client()

        # Protected routes take the superadmin secret on every request; there is no user name or login.
        self.admin = {"X-Admin-Secret": quote(auth.SUPERADMIN_PASS)}

    def tearDown(self):
        from src.devices.scale import get_uart_reader
        get_uart_reader().stop()
        import sqlite3

        from src.config.store import get_config_db_path
        with sqlite3.connect(get_config_db_path()) as conn:
            conn.execute("DELETE FROM runtime_config;")
        config.runtime.reload()

    def _page_with_assets(self, route="/"):
        """The page's HTML followed by every /static/js and /static/css file it links, each of which must load."""
        html = self.client.get(route).get_data(as_text=True)
        assets = re.findall(r'(?:src|href)="(/static/(?:js|css)/[^"]+)"', html)
        self.assertTrue(assets)
        for url in assets:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, url)
            html += res.get_data(as_text=True)
        return html

    def test_get_index_html(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/html", res.content_type)
        html = self._page_with_assets()
        self.assertIn("Janus Hermes", html)
        self.assertIn("/static/tailwindcss.js", html)
        self.assertIn("/static/lucide.min.js", html)
        self.assertNotIn("unpkg.com", html)
        self.assertNotIn("cdn.jsdelivr.net", html)
        self.assertIn("NO_PLATE_DETECTED", html)
        self.assertIn("ANPR_CONNECTION_ERROR", html)

    def test_index_html_ui_consistency_elements(self):
        html = self._page_with_assets()
        for view in ("overview", "scale", "anpr", "cloud", "wifi", "telemetry", "config"):
            self.assertIn(f'id="view-{view}"', html)
        self.assertIn('id="clear-wifi-btn"', html)
        self.assertIn("toggleWifiFormPasswordVisibility", html)
        self.assertIn('id="wifi-vault-badge"', html)
        self.assertIn('id="wifi-eye-icon"', html)
        self.assertIn('id="breadcrumb-parent"', html)
        self.assertIn('id="ov-sb-badge"', html)
        self.assertIn('id="anpr-live-status-pill"', html)
        self.assertIn('id="admin-login-overlay"', html)
        self.assertNotIn('id="admin-login-userid"', html)
        self.assertIn('id="admin-login-password"', html)
        self.assertIn("handleAdminLogin", html)
        self.assertNotIn('id="wifi-login-overlay"', html)
        self.assertNotIn('id="config-login-overlay"', html)
        self.assertIn("syncTabFromUrl", html)
        self.assertIn("hashchange", html)
        self.assertIn("popstate", html)

    def test_static_assets_served(self):
        res_tw = self.client.get("/static/tailwindcss.js")
        self.assertEqual(res_tw.status_code, 200)
        self.assertIn("javascript", res_tw.content_type)
        self.assertGreater(len(res_tw.get_data()), 1000)

        res_lucide = self.client.get("/static/lucide.min.js")
        self.assertEqual(res_lucide.status_code, 200)
        self.assertIn("javascript", res_lucide.content_type)
        self.assertGreater(len(res_lucide.get_data()), 1000)

    def test_subsystem_page_routes(self):
        for route in ("/scale", "/anpr", "/cloud", "/wifi", "/telemetry", "/config", "/admin"):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200)
            self.assertIn("text/html", res.content_type)

    def test_get_api_status(self):
        res = self.client.get("/api/status")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["status"], "healthy")
        self.assertIn("scale", data)
        self.assertIn("argus", data)
        self.assertIn("cloud", data)
        self.assertNotIn("configured", data["cloud"])
        self.assertNotIn("device_id", data["cloud"])
        self.assertNotIn("device_key", data["cloud"])
        self.assertNotIn("cameras", data)
        self.assertNotIn("anpr_camera_urls", data.get("config", {}))
        self.assertNotIn("serial_port", data.get("scale", {}))

    def test_api_status_anonymous_omits_sensitive_fields(self):
        body = self.client.get("/api/status").get_json()
        for key in ("events", "config", "latest_weighment", "error_counts"):
            self.assertNotIn(key, body)
        self.assertNotIn("ssid", body["wifi"])
        self.assertIn("connected", body["wifi"])
        self.assertIn("hotspot_active", body["wifi"])
        self.assertIn("auth_failing", body["cloud"])

    def test_api_status_anonymous_reports_unsent_weighments(self):
        from src.core.telemetry import record_unsent_weighment

        self.assertEqual(self.client.get("/api/status").get_json()["cloud"]["unsent_weighments"], 0)
        record_unsent_weighment()
        body = self.client.get("/api/status").get_json()
        self.assertEqual(body["cloud"]["unsent_weighments"], 1)

    def test_api_status_with_credentials_includes_sensitive_fields(self):
        res = self.client.get("/api/status", headers=self.admin)
        body = res.get_json()
        for key in ("events", "config", "latest_weighment", "error_counts"):
            self.assertIn(key, body)
        self.assertIn("ssid", body["wifi"])
        self.assertNotIn("center_id", body["cloud"])

    def test_login_and_logout_routes_are_gone(self):
        self.assertEqual(self.client.post("/api/login", json={}).status_code, 404)
        self.assertEqual(self.client.post("/api/logout").status_code, 404)

    def test_wrong_password_is_rejected(self):
        res = self.client.get("/api/config", headers={"X-Admin-Secret": "not-the-password"})
        self.assertEqual(res.status_code, 401)

    def test_non_ascii_credentials_are_rejected_not_a_500(self):
        res = self.client.get("/api/config", headers={"X-Admin-Secret": quote("pässwort")})
        self.assertEqual(res.status_code, 401)

    def test_non_ascii_password_can_sign_in(self):
        with patch.object(auth, "SUPERADMIN_PASS", "pässwort-123"):
            res = self.client.get("/api/config", headers={"X-Admin-Secret": quote("pässwort-123")})
        self.assertEqual(res.status_code, 200)

    def test_post_api_config_rejects_unvalidated_single_camera_url(self):
        res = self.client.post("/api/config", json={"anpr_camera_url": "file:///etc/passwd"}, headers=self.admin)
        self.assertEqual(res.status_code, 400)

    def test_basic_auth_is_not_accepted(self):
        basic = base64.b64encode(f"superadmin:{auth.SUPERADMIN_PASS}".encode()).decode()
        res = self.client.get("/api/config", headers={"Authorization": f"Basic {basic}"})
        self.assertEqual(res.status_code, 401)

    def test_get_saved_wifi_requires_auth(self):
        self.assertEqual(self.client.get("/api/wifi/saved").status_code, 401)

    def test_get_api_config_unauthorized(self):
        res = self.client.get("/api/config")
        self.assertEqual(res.status_code, 401)
        data = res.get_json()
        self.assertFalse(data.get("success", True))

    def test_post_api_wifi_success(self):
        payload = {"ssid": "TestRouter_5G", "password": "SecretPassword123"}
        res = self.client.post(
            "/api/wifi",
            data=json.dumps(payload),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data.get("success"))
        self.assertEqual(config.wifi_ssid, "TestRouter_5G")
        self.assertEqual(wifi_vault.get_wifi_password("TestRouter_5G"), "SecretPassword123")

    def test_post_api_wifi_saves_to_vault_and_allows_reconnect_without_password(self):
        # 1. Save network with password
        res = self.client.post(
            "/api/wifi",
            data=json.dumps({"ssid": "Vault_Net", "password": "VaultSecret999"}),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)

        # 2. Query /api/wifi/saved
        saved_res = self.client.get("/api/wifi/saved", headers=self.admin)
        self.assertEqual(saved_res.status_code, 200)
        saved_data = saved_res.get_json()
        self.assertTrue(saved_data.get("success"))
        ssids = [n["ssid"] for n in saved_data.get("networks", [])]
        self.assertIn("Vault_Net", ssids)
        for net in saved_data["networks"]:
            self.assertNotIn("password", net)

        # 3. 1-click Reconnect without providing password
        reconnect_res = self.client.post(
            "/api/wifi",
            data=json.dumps({"ssid": "Vault_Net", "password": ""}),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(reconnect_res.status_code, 200)
        self.assertEqual(wifi_vault.get_wifi_password("Vault_Net"), "VaultSecret999")

    def test_delete_saved_wifi_network(self):
        # Seed network
        self.client.post(
            "/api/wifi",
            data=json.dumps({"ssid": "Delete_Me", "password": "SecretPassword"}),
            headers=self.admin,
            content_type="application/json",
        )
        # Delete network
        del_res = self.client.delete(
            "/api/wifi/saved/Delete_Me",
            headers=self.admin,
        )
        self.assertEqual(del_res.status_code, 200)

        # Confirm gone
        saved_res = self.client.get("/api/wifi/saved", headers=self.admin)
        ssids = [n["ssid"] for n in saved_res.get_json().get("networks", [])]
        self.assertNotIn("Delete_Me", ssids)

        # Delete non-existent returns 404
        del_res404 = self.client.delete(
            "/api/wifi/saved/NonExistent",
            headers=self.admin,
        )
        self.assertEqual(del_res404.status_code, 404)

    def test_post_api_wifi_empty_ssid_error(self):
        payload = {"ssid": "", "password": "password"}
        res = self.client.post(
            "/api/wifi",
            data=json.dumps(payload),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 400)

    def test_post_api_wifi_clear(self):
        res = self.client.post(
            "/api/wifi/clear",
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data.get("success"))
        self.assertEqual(config.wifi_ssid, "")
        self.assertEqual(wifi_vault.get_saved_wifi_networks(), [])

    def test_get_api_config_excludes_credentials(self):
        res = self.client.get(
            "/api/config",
            headers=self.admin,
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertNotIn("device_id", data)
        self.assertNotIn("device_key", data)
        self.assertNotIn("center_id", data)
        self.assertEqual(data["min_weight"], 200.0)
        self.assertIn("anpr_camera_urls", data)
        self.assertIn("stability_duration", data)
        self.assertIn("stability_tolerance", data)
        self.assertEqual(data["anpr_crop_padding"], 0)

    @patch("src.web.blueprints.api.settings._apply_uart_config_changes")
    def test_post_api_config_success(self, _mock_uart_restart):
        payload = {
            "min_weight": 120.5,
            "serial_port": " /dev/ttyUSB0 ",
            "serial_baudrate": 9600,
            "stability_duration": 8.0,
            "stability_tolerance": 1.5,
            "anpr_camera_url": "http://192.168.1.150/snapshot",
            "auxiliary_camera_urls": ["http://192.168.1.151/snapshot"],
            "anpr_crop_padding": 120,
        }
        res = self.client.post(
            "/api/config",
            data=json.dumps(payload),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(config.weight_threshold, 120.5)
        self.assertEqual(config.serial_port, "/dev/ttyUSB0")
        self.assertEqual(config.stability_duration, 8.0)
        self.assertEqual(config.stability_tolerance, 1.5)
        self.assertEqual(config.anpr_camera_url, "http://192.168.1.150/snapshot")
        self.assertEqual(config.anpr_crop_padding, 120)
        self.assertEqual(self.client.get("/api/config", headers=self.admin).get_json()["anpr_crop_padding"], 120)

    def test_post_api_config_with_multiple_anpr_cameras(self):
        payload = {
            "anpr_camera_urls": [
                "http://127.0.0.1:8999/front",
                "http://127.0.0.1:8999/rear",
            ],
            "auxiliary_camera_urls": ["http://127.0.0.1:8999/overview"],
        }
        res = self.client.post(
            "/api/config",
            data=json.dumps(payload),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(config.anpr_camera_urls), 2)
        self.assertEqual(config.anpr_camera_urls[0], "http://127.0.0.1:8999/front")
        self.assertEqual(config.anpr_camera_urls[1], "http://127.0.0.1:8999/rear")
        self.assertEqual(config.anpr_camera_url, "http://127.0.0.1:8999/front")



    def test_post_api_config_unauthorized(self):
        res = self.client.post(
            "/api/config",
            data=json.dumps({"min_weight": 100.0}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 401)

    def test_post_api_config_invalid_payload(self):
        res = self.client.post(
            "/api/config",
            data=json.dumps({"min_weight": -50.0}),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 400)

    def test_post_api_config_invalid_stability(self):
        res = self.client.post(
            "/api/config",
            data=json.dumps({"stability_duration": 120.0}),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("Stability duration", res.get_json()["error"])

        res2 = self.client.post(
            "/api/config",
            data=json.dumps({"stability_tolerance": -5.0}),
            headers=self.admin,
            content_type="application/json",
        )
        self.assertEqual(res2.status_code, 400)
        self.assertIn("Stability tolerance", res2.get_json()["error"])

    def test_404_not_found(self):
        res = self.client.get("/api/unknown_endpoint")
        self.assertEqual(res.status_code, 404)
        data = res.get_json()
        self.assertIn("error", data)

    def test_check_argus_online_root_endpoint(self):
        from unittest.mock import MagicMock, patch

        from src.web.blueprints.api.status import _check_argus_online

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"name": "Argus ANPR", "status": "running"}

        with patch("requests.get", return_value=mock_resp) as mock_get:
            online = _check_argus_online("http://127.0.0.1:8000/recognize")
            self.assertTrue(online)
            mock_get.assert_called_with("http://127.0.0.1:8000/", timeout=1.5)

    def test_check_argus_online_offline(self):
        from unittest.mock import patch

        import requests

        from src.web.blueprints.api.status import _check_argus_online

        with patch("requests.get", side_effect=requests.RequestException("Connection refused")):
            online = _check_argus_online("http://127.0.0.1:8000/recognize")
            self.assertFalse(online)

    def test_server_lifecycle(self):
        server = FallbackWebServer(host="127.0.0.1", port=0)  # OS-assigned: no clash with parallel runs
        server.start()
        self.assertTrue(server._is_running)
        server.stop()
        self.assertFalse(server._is_running)

    def test_networks_endpoint(self):
        res = self.client.get("/api/networks")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["success"])
        self.assertIsInstance(res.get_json()["networks"], list)

    def test_removed_duplicate_routes_are_gone(self):
        for route in ("/networks", "/api/wifi/scan", "/errors"):
            self.assertEqual(self.client.get(route).status_code, 404, route)

    def test_captive_portal_probes(self):
        with patch("src.web.blueprints.views.is_wifi_connected", return_value=False):
            res_gen = self.client.get("/generate_204")
            self.assertEqual(res_gen.status_code, 302)
            self.assertIn("/wifi", res_gen.headers.get("Location", ""))

            res_cna = self.client.get("/hotspot-detect.html")
            self.assertEqual(res_cna.status_code, 302)

        with patch("src.web.blueprints.views.is_wifi_connected", return_value=True):
            res_online = self.client.get("/generate_204")
            self.assertEqual(res_online.status_code, 204)

    def test_wifi_portal_view(self):
        res = self.client.get("/wifi_portal")
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/html", res.content_type)
        self.assertIn("function handleLogin", self._page_with_assets("/wifi_portal"))


if __name__ == "__main__":
    unittest.main()
