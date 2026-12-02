from __future__ import annotations

import functools
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

from flask import jsonify, request

from src.config.env import required

SUPERADMIN_PASS = required("SUPERADMIN_PASS")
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


def verify_password(password: str) -> bool:
    """Constant-time check of the superadmin password."""
    # bytes: compare_digest rejects non-ASCII str
    return secrets.compare_digest(password.encode(), SUPERADMIN_PASS.encode())


ADMIN_SECRET_HEADER = "X-Admin-Secret"


def is_admin_request() -> bool:
    """True when the request carries the superadmin secret in X-Admin-Secret (URL-encoded).

    There is no user name, login or session: every protected request is checked. A wrong secret
    counts towards the per-IP rate limit; a request without one does not.
    """
    raw = request.headers.get(ADMIN_SECRET_HEADER)
    if raw is None:
        return False
    client_ip = request.remote_addr or "unknown"
    if is_rate_limited(client_ip):
        return False
    if verify_password(unquote(raw)):  # URL-encoded: header values must be Latin-1, the secret may not be
        return True
    record_failed_login(client_ip)
    return False


def admin_required(func: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator ensuring the request carries the superadmin secret."""
    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if is_rate_limited(request.remote_addr or "unknown"):
            return jsonify({"success": False, "error": "Too many failed attempts. Please wait 60 seconds."}), 429
        if is_admin_request():
            return func(*args, **kwargs)
        return jsonify({"success": False, "error": "Unauthorized. Superadmin password required."}), 401

    return wrapper


def reset_auth_state() -> None:
    """Resets the failed-attempt counter (useful for testing)."""
    with _login_lock:
        _failed_login_attempts.clear()
