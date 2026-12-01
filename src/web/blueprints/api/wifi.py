"""wifi.py — /api/networks and /api/wifi/*: scan, saved networks, connect, clear."""

from __future__ import annotations

from typing import Any

from flask import jsonify, request

from src.config import config
from src.core.telemetry import record_system_event
from src.web.auth import auth_required
from src.web.blueprints.api.blueprint import api_bp


@api_bp.route("/networks", methods=["GET"])
@api_bp.route("/wifi/scan", methods=["GET"])
def get_scanned_networks():
    """Returns scanned Wi-Fi access points via nmcli."""
    from src.devices.wifi import get_available_networks
    return jsonify({"success": True, "networks": get_available_networks()}), 200


@api_bp.route("/wifi/saved", methods=["GET"])
@auth_required
def get_saved_wifi():
    """Returns saved Wi-Fi networks (SSID and metadata, no passwords)."""
    from src.core.wifi_vault import get_saved_wifi_networks
    networks = get_saved_wifi_networks()
    return jsonify({"success": True, "networks": networks}), 200


@api_bp.route("/wifi/saved/<path:ssid>", methods=["DELETE"])
@auth_required
def delete_saved_wifi(ssid: str):
    """Deletes a saved Wi-Fi network from the persistent vault."""
    from src.core.wifi_vault import delete_saved_wifi_network
    deleted = delete_saved_wifi_network(ssid)
    if deleted:
        record_system_event("CONFIG", f"Removed network '{ssid}' from saved Wi-Fi vault.")
        return jsonify({"success": True, "message": f"Network '{ssid}' removed."}), 200
    return jsonify({"success": False, "error": f"Network '{ssid}' not found."}), 404


@api_bp.route("/wifi", methods=["POST"])
@auth_required
def post_wifi():
    """Provisions facility Wi-Fi credentials and attempts immediate network connection."""
    data: dict[str, Any] = request.get_json(silent=True) or {}
    ssid = str(data.get("ssid", "")).strip()
    password = str(data.get("password", ""))

    if not ssid:
        return jsonify({"success": False, "error": "SSID cannot be empty"}), 400

    from src.core.wifi_vault import get_wifi_password, save_wifi_network

    # If no password provided, check if network is already saved in vault
    if not password:
        stored_password = get_wifi_password(ssid)
        if stored_password:
            password = stored_password

    if password:
        save_wifi_network(ssid, password)

    config.update_wifi_credentials(ssid, password)
    record_system_event("CONFIG", f"Saved Wi-Fi SSID '{ssid}' to persistent storage. Attempting connection...")

    from src.devices.wifi import connect_to_wifi
    is_connected, msg = connect_to_wifi(ssid, password)

    if is_connected:
        record_system_event("WIFI", f"Successfully connected to '{ssid}'.")
        return jsonify({
            "success": True,
            "message": f"Saved and successfully connected to Wi-Fi '{ssid}'.",
        }), 200

    record_system_event("WIFI", f"Failed connecting to '{ssid}': {msg}")
    return jsonify({
        "success": False,
        "message": f"Saved to config, but connection failed: {msg}",
    }), 400


@api_bp.route("/wifi/clear", methods=["POST"])
@auth_required
def post_wifi_clear():
    """Clears saved Wi-Fi credentials from persistent storage and vault."""
    from src.core.wifi_vault import clear_saved_wifi_networks
    config.clear_wifi_credentials()
    clear_saved_wifi_networks()
    record_system_event("CONFIG", "Wi-Fi credentials cleared from persistent storage.")
    return jsonify({
        "success": True,
        "message": "Wi-Fi credentials cleared from persistent storage.",
    }), 200
