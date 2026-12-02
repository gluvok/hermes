"""settings.py — GET and POST /api/config."""

from __future__ import annotations

from typing import Any

from flask import jsonify, request
from loguru import logger

from src.config import config
from src.core.telemetry import record_system_event
from src.web.auth import admin_required
from src.web.blueprints.api.blueprint import api_bp
from src.web.validation import validate_config_payload


def _apply_uart_config_changes(
    serial_port: str | None,
    serial_baudrate: int | None,
    old_port: str,
    old_baud: int,
) -> None:
    """Restarts UART reader if serial port or baudrate was modified."""
    port_changed = bool(serial_port and serial_port != old_port)
    baud_changed = bool(serial_baudrate and serial_baudrate != old_baud)
    if not (port_changed or baud_changed):
        return

    try:
        from src.devices.scale import get_uart_reader
        get_uart_reader().restart(config.serial_port, config.serial_baudrate)
        record_system_event(
            "SCALE",
            f"Re-opened UART serial port {config.serial_port} @ {config.serial_baudrate} baud.",
        )
    except (AttributeError, OSError, RuntimeError) as uart_err:
        logger.error(f"[Config] Error restarting UART reader: {uart_err}")


@api_bp.route("/config", methods=["GET"])
@admin_required
def get_config():
    """Returns current system configuration values."""
    return jsonify({
        "min_weight": config.weight_threshold,
        "serial_port": config.serial_port,
        "serial_baudrate": config.serial_baudrate,
        "stability_duration": config.stability_duration,
        "stability_tolerance": config.stability_tolerance,
        "anpr_camera_url": config.anpr_camera_url,
        "anpr_camera_urls": config.anpr_camera_urls,
        "auxiliary_camera_urls": config.auxiliary_camera_urls,
        "anpr_crop_padding": config.anpr_crop_padding,
        "anpr_server_url": config.anpr_server_url,
    }), 200


@api_bp.route("/config", methods=["POST"])
@admin_required
def post_config():
    """Updates system configuration parameters with strict input sanitization."""
    data: dict[str, Any] = request.get_json(silent=True) or {}
    is_valid, error_msg = validate_config_payload(data)
    if not is_valid:
        return jsonify({"success": False, "error": error_msg or "Invalid config."}), 400

    serial_port = data.get("serial_port")
    if isinstance(serial_port, str):
        serial_port = serial_port.strip()  # what the validator matched

    old_port = config.serial_port
    old_baud = config.serial_baudrate

    config.update_system_config(
        min_weight=data.get("min_weight"),
        serial_port=serial_port,
        serial_baudrate=data.get("serial_baudrate"),
        stability_duration=data.get("stability_duration"),
        stability_tolerance=data.get("stability_tolerance"),
        anpr_camera_url=data.get("anpr_camera_url"),
        anpr_camera_urls=data.get("anpr_camera_urls"),
        auxiliary_camera_urls=data.get("auxiliary_camera_urls"),
        anpr_crop_padding=data.get("anpr_crop_padding"),
    )

    _apply_uart_config_changes(
        serial_port,
        data.get("serial_baudrate"),
        old_port,
        old_baud,
    )

    record_system_event("CONFIG", "System configuration updated via web interface.")
    return jsonify({
        "success": True,
        "message": "System configuration saved and applied dynamically in real-time.",
    }), 200
