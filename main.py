"""
main.py — Gluvok Weighment & ANPR Integration
==============================================
Core weighment indicator and ANPR multi-camera capture application.

Layer architecture:
  src/core/         — Session lifecycle coordinator & 10s stability state machine
  src/devices/      — Hardware drivers (Scale serial stream, Cameras, Wi-Fi watchdog)
  src/integrations/ — External services (Argus ANPR microservice, Gluvok Cloud API)
  src/web/          — Diagnostics web console (:8080) & local REST APIs
  src/config/       — Centralized settings & operational constants
"""

import logging
import signal
import sys
import time

# ── Logging setup ─────────────────────────────────────────────────────────────
from src.core.logger import setup_colored_logging

setup_colored_logging(level=logging.INFO)
logger = logging.getLogger(__name__)

# ── Import decoupled layer modules ───────────────────────────────────────────
from src.config import config
from src.config.constants import OFFLINE_QUEUE_ENABLED
from src.core import (
    init_db,
    scale_state_machine,
    session_manager,
)
from src.core.outbox import (
    is_outbox_drain_running,
    start_outbox_drain,
    stop_outbox_drain,
)
from src.devices import (
    get_uart_reader,
    is_watchdog_running,
    is_wifi_connected,
    led_controller,
    log_camera_fleet,
    start_wifi_watchdog,
    stop_emergency_hotspot,
    stop_wifi_watchdog,
)
from src.web import start_web_server, stop_web_server
from src.web.auth import require_runtime_secrets


# ── Graceful shutdown ─────────────────────────────────────────────────────────
def shutdown(signum, frame):
    logger.info("\n[Main] Shutdown signal received. Cleaning up...")
    led_controller.cleanup()
    get_uart_reader().stop()
    stop_web_server()
    stop_wifi_watchdog()
    stop_outbox_drain()
    stop_emergency_hotspot()
    session_manager.reset_session()
    sys.exit(0)



signal.signal(signal.SIGINT,  shutdown)
signal.signal(signal.SIGTERM, shutdown)

# ─────────────────────────────────────────────────────────────────────────────
#  SETUP
# ─────────────────────────────────────────────────────────────────────────────
def _warn_if_gil_enabled() -> None:
    """Hermes is pinned to free-threaded 3.14t; an extension without Py_mod_gil silently re-enables the GIL."""
    if sys._is_gil_enabled():
        logger.warning("[Main] GIL is enabled (not CPython 3.14t, or an extension turned it on); worker threads will serialize.")


def setup():
    require_runtime_secrets()
    _warn_if_gil_enabled()
    logger.info("")
    logger.info("==============================================")
    logger.info("Gluvok Weighment & ANPR System Starting...")
    logger.info("==============================================")

    # Initialize RGB LED indicator: Green (1s) -> Red (1s) -> Blue (1s) -> Idle
    led_controller.startup_test(delay=1.0)
    led_controller.set_network_status(is_wifi_connected())

    # Start UART scale reader thread
    get_uart_reader().start()

    # Start fallback diagnostics and Wi-Fi configuration web server
    start_web_server(port=8080)

    # Start automatic Wi-Fi watchdog & emergency hotspot monitor
    start_wifi_watchdog(interval=1.0)

    # Initialize SQLite database for Wi-Fi credentials and system settings
    init_db()

    # Replay weighments whose upload failed (survives restarts: rows live in SQLite)
    if OFFLINE_QUEUE_ENABLED:
        start_outbox_drain()

    # Log active client settings
    logger.info(
        f"[Config] Device ID: {config.device_id} | "
        f"Center ID: {config.center_id} | "
        f"Threshold: {config.weight_threshold:.1f} kg"
    )

    # Log camera topology (Main ANPR vs Auxiliary cameras)
    log_camera_fleet()

    # Verify Gluvok Cloud device credentials
    if config.device_key:
        logger.info(f"[Auth] Gluvok device key configured (Device ID: {config.device_id or 'none'})")
    else:
        logger.warning("[Auth] Gluvok device key (device_key) not configured in client_config.py.")


def _supervise_threads() -> None:
    reader = get_uart_reader()
    if not reader.is_alive():
        logger.error("[Main] UART reader thread is dead. Restarting...")
        reader.start()
    if not is_watchdog_running():
        logger.error("[Main] Wi-Fi watchdog thread is dead. Restarting...")
        start_wifi_watchdog(interval=1.0)
    if OFFLINE_QUEUE_ENABLED and not is_outbox_drain_running():
        logger.error("[Main] Outbox drain thread is dead. Restarting...")
        start_outbox_drain()


def loop():
    _supervise_threads()
    completed_package = session_manager.check_session_progress()
    if completed_package:
        scale_state_machine._trigger_upload(completed_package)
    time.sleep(1)

# ─────────────────────────────────────────────────────────────────────────────
#  Entry point
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    setup()
    while True:
        try:
            loop()
        except KeyboardInterrupt:
            break
