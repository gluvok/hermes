from __future__ import annotations

import functools
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any

from decouple import config as env
from flask import jsonify, request

SUPERADMIN_USER = env("SUPERADMIN_USER", default="superadmin")
SUPERADMIN_PASS = env("SUPERADMIN_PASS", default="")
RATE_LIMIT_WINDOW_SECONDS = 60.0
MAX_FAILED_LOGIN_ATTEMPTS = 5

# ponytail: keyed by IP, pruned per key on check; a LAN host cycling IPs can grow it, add a size cap if that's ever seen
_failed_login_attempts: dict[str, list[float]] = {}
_login_lock = threading.Lock()


def is_rate_limited(key: str = "") -> bool:
    """Brute force mitigation: max 5 failed logins per client key within 60 seconds."""
    now = time.time()
    with _login_lock:
        recent = [
            t for t in _failed_login_attempts.get(key, [])
            if now - t < RATE_LIMIT_WINDOW_SECONDS
        ]
        if recent:
            _failed_login_attempts[key] = recent
        else:
            _failed_login_attempts.pop(key, None)
        return len(recent) >= MAX_FAILED_LOGIN_ATTEMPTS


def record_failed_login(key: str = "") -> None:
    """Records a failed authentication attempt timestamp for a client key."""
    with _login_lock:
        _failed_login_attempts.setdefault(key, []).append(time.time())


def require_runtime_secrets() -> None:
    """Refuse to start without the secrets that used to have committed defaults (#33)."""
    missing = [n for n in ("SUPERADMIN_PASS", "HERMES_HOTSPOT_PASS") if not env(n, default="")]
    if missing:
        raise SystemExit(f"Missing required environment: {', '.join(missing)} (see data/hermes.env)")


def verify_credentials(userid: str, password: str) -> bool:
    """Constant-time verification of superadmin credentials."""
    if not SUPERADMIN_PASS:
        return False
    # bytes: compare_digest rejects non-ASCII str
    user_ok = secrets.compare_digest(userid.strip().encode(), SUPERADMIN_USER.encode())
    pass_ok = secrets.compare_digest(password.encode(), SUPERADMIN_PASS.encode())
    return user_ok and pass_ok


def is_admin_request() -> bool:
    """True when the request carries valid superadmin HTTP Basic credentials.

    There is no login or session: every protected request is checked. A wrong attempt counts
    towards the per-IP rate limit; a request without credentials does not.
    """
    auth = request.authorization
    if auth is None:
        return False
    client_ip = request.remote_addr or "unknown"
    if is_rate_limited(client_ip):
        return False
    if auth.type == "basic" and verify_credentials(auth.username or "", auth.password or ""):
        return True
    record_failed_login(client_ip)
    return False


def admin_required(func: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator ensuring the request carries valid superadmin credentials."""
    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if is_rate_limited(request.remote_addr or "unknown"):
            return jsonify({"success": False, "error": "Too many failed attempts. Please wait 60 seconds."}), 429
        if is_admin_request():
            return func(*args, **kwargs)
        return jsonify({"success": False, "error": "Unauthorized. Superadmin credentials required."}), 401

    return wrapper


def reset_auth_state() -> None:
    """Resets the failed-attempt counter (useful for testing)."""
    with _login_lock:
        _failed_login_attempts.clear()
