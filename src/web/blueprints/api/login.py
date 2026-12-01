"""login.py — POST /api/login and /api/logout."""

from __future__ import annotations

import time
from typing import Any

from flask import jsonify, request

from src.core.telemetry import record_system_event
from src.web.auth import (
    create_session_token,
    extract_auth_token,
    is_rate_limited,
    record_failed_login,
    revoke_session_token,
    verify_credentials,
)
from src.web.blueprints.api.blueprint import api_bp


@api_bp.route("/login", methods=["POST"])
def login():
    """Authenticates superadmin credentials and issues a session token."""
    client_ip = request.remote_addr or "unknown"
    if is_rate_limited(client_ip):
        return jsonify({
            "success": False,
            "error": "Too many failed login attempts. Please wait 60 seconds.",
        }), 429

    data: dict[str, Any] = request.get_json(silent=True) or {}
    userid = str(data.get("userid", "")).strip()
    password = str(data.get("password", ""))

    if verify_credentials(userid, password):
        token = create_session_token()
        record_system_event("AUTH", f"Superadmin user '{userid}' signed in successfully.")
        return jsonify({
            "success": True,
            "message": "Authentication successful.",
            "token": token,
        }), 200

    record_failed_login(client_ip)
    record_system_event("AUTH", f"Failed authentication attempt from {client_ip}.")
    time.sleep(0.5)
    return jsonify({
        "success": False,
        "error": "Invalid user ID or password.",
    }), 401


@api_bp.route("/logout", methods=["POST"])
def logout():
    """Revokes the presented session token. Safe to call without a valid token."""
    revoke_session_token(extract_auth_token())
    return jsonify({"success": True}), 200
