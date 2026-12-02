from urllib.parse import quote

from src.web import auth
from src.web.app import create_app


def _get_config(c, ip, secret):
    return c.get("/api/config", headers={"X-Admin-Secret": quote(secret)}, environ_base={"REMOTE_ADDR": ip})


def test_failures_from_one_ip_do_not_block_another():
    auth.reset_auth_state()
    c = create_app({"TESTING": True}).test_client()
    for _ in range(5):
        assert _get_config(c, "10.0.0.66", "wrong").status_code == 401
    assert _get_config(c, "10.0.0.66", "wrong").status_code == 429
    assert _get_config(c, "10.0.0.66", auth.SUPERADMIN_PASS).status_code == 429  # locked out, even when right
    assert _get_config(c, "10.0.0.5", auth.SUPERADMIN_PASS).status_code == 200


def test_requests_without_a_secret_do_not_count_as_failures():
    auth.reset_auth_state()
    c = create_app({"TESTING": True}).test_client()
    for _ in range(10):
        assert c.get("/api/config", environ_base={"REMOTE_ADDR": "10.0.0.9"}).status_code == 401
    assert _get_config(c, "10.0.0.9", auth.SUPERADMIN_PASS).status_code == 200


def test_status_cannot_be_used_to_guess_the_secret_unthrottled():
    auth.reset_auth_state()
    c = create_app({"TESTING": True}).test_client()
    for _ in range(5):
        c.get("/api/status", headers={"X-Admin-Secret": "wrong"}, environ_base={"REMOTE_ADDR": "10.0.0.8"})
    assert _get_config(c, "10.0.0.8", auth.SUPERADMIN_PASS).status_code == 429


def test_submitted_secret_never_reaches_status():
    auth.reset_auth_state()
    c = create_app({"TESTING": True}).test_client()
    _get_config(c, "10.0.0.66", "<b>x</b>")
    assert "<b>x</b>" not in c.get("/api/status").get_data(as_text=True)
