"""
main.py — Janus Weighment & ANPR Integration
==============================================
Core weighment indicator and ANPR multi-camera capture application.

Layer architecture:
  src/core/         — Session lifecycle coordinator & 10s stability state machine
  src/devices/      — Hardware drivers (Scale serial stream, Cameras, Wi-Fi watchdog)
  src/integrations/ — External services (Argus ANPR microservice, Janus Cloud API)
  src/web/          — Diagnostics web console (:8080) & local REST APIs
  src/config/       — Centralized settings & operational constants
"""

import signal
import sys
import time

from loguru import logger

from src.logger import setup_logging

setup_logging()

from src.config import config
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


def _warn_if_gil_enabled() -> None:
    """Hermes is pinned to free-threaded 3.14t; an extension without Py_mod_gil silently re-enables the GIL."""
    if sys._is_gil_enabled():
        logger.warning("[Main] GIL is enabled (not CPython 3.14t, or an extension turned it on); worker threads will serialize.")


def setup():
    _warn_if_gil_enabled()
    logger.info("")
    logger.info("==============================================")
    logger.info("Janus Weighment & ANPR System Starting...")
    logger.info("==============================================")

    led_controller.startup_test(delay=1.0)
    led_controller.set_network_status(is_wifi_connected())

    get_uart_reader().start()

    start_web_server(port=8080)

    start_wifi_watchdog(interval=1.0)

    init_db()

    # Replay weighments whose upload failed (survives restarts: rows live in SQLite)
    if config.offline_queue_enabled:
        start_outbox_drain()

    logger.info(f"[Config] Threshold: {config.weight_threshold:.1f} kg")

    log_camera_fleet()


def _supervise_threads() -> None:
    reader = get_uart_reader()
    if not reader.is_alive():
        logger.error("[Main] UART reader thread is dead. Restarting...")
        reader.start()
    if not is_watchdog_running():
        logger.error("[Main] Wi-Fi watchdog thread is dead. Restarting...")
        start_wifi_watchdog(interval=1.0)
    if config.offline_queue_enabled and not is_outbox_drain_running():
        logger.error("[Main] Outbox drain thread is dead. Restarting...")
        start_outbox_drain()


def loop():
    _supervise_threads()
    completed_package = session_manager.check_session_progress()
    if completed_package:
        scale_state_machine._trigger_upload(completed_package)
    time.sleep(1)


if __name__ == "__main__":
    setup()
    while True:
        try:
            loop()
        except KeyboardInterrupt:
            break
