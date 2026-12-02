"""watchdog.py — Flap-debounced background Wi-Fi connectivity watchdog."""
from __future__ import annotations

import logging
import threading
import time

from src.core.wifi_vault import get_saved_wifi_networks, get_wifi_password
from src.devices.wifi import hotspot
from src.devices.wifi.activity import is_nmcli_busy, is_watchdog_suspended
from src.devices.wifi.connection import connect_to_wifi
from src.devices.wifi.connectivity import is_network_connected
from src.devices.wifi.hotspot import is_hotspot_active
from src.devices.wifi.scanner import scan_networks

logger = logging.getLogger(__name__)
_watchdog_thread: threading.Thread | None = None
_running = False

HOTSPOT_START_RETRY_S = 30.0  # a hotspot that will not start is not retried every tick
SAVED_WIFI_RETRY_S = 120.0  # while the hotspot is up, how often to look for a saved network
_last_hotspot_start = float("-inf")
_last_saved_wifi_try = float("-inf")

def notify_network_status(online: bool) -> None:
    """State machine first, so an LED fault can't stop the weighment from going offline (#13)."""
    for mod, attr in (("src.core.stability", "scale_state_machine"), ("src.devices.led", "led_controller")):
        try:
            getattr(__import__(mod, fromlist=[attr]), attr).set_network_status(online)
        except Exception:
            logger.exception("[Watchdog] %s.set_network_status failed", attr)


def _try_saved_wifi() -> None:
    """Rejoins a saved network that is back in range.

    In AP mode the radio is not a client, so the facility Wi-Fi returning is never noticed on its
    own. connect_to_wifi() drops the hotspot to try, and raises it again if the attempt fails.
    """
    visible = {net["ssid"] for net in scan_networks()}
    for saved in get_saved_wifi_networks():  # most recently used first
        ssid = saved["ssid"]
        if ssid in visible and (password := get_wifi_password(ssid)) is not None:
            logger.info("[Watchdog] Saved network '%s' is in range. Leaving hotspot to rejoin it...", ssid)
            connect_to_wifi(ssid, password)
            return


def _recover_offline() -> None:
    """Offline past the threshold: raise the hotspot, or look for a way back if it is already up."""
    global _last_hotspot_start, _last_saved_wifi_try
    now = time.monotonic()
    if is_hotspot_active():
        if now - _last_saved_wifi_try >= SAVED_WIFI_RETRY_S:
            _last_saved_wifi_try = now
            _try_saved_wifi()
    elif now - _last_hotspot_start >= HOTSPOT_START_RETRY_S:
        _last_hotspot_start = _last_saved_wifi_try = now  # first look for saved Wi-Fi a full interval from now
        logger.warning("[Watchdog] Wi-Fi lost. Activating hotspot...")
        hotspot.start_emergency_hotspot()


def _watchdog_tick(fails: int, threshold: int) -> int:
    global _last_hotspot_start
    if is_watchdog_suspended() or is_nmcli_busy():
        return fails
    if is_network_connected():
        _last_hotspot_start = float("-inf")  # the next outage raises the hotspot at once
        notify_network_status(True)
        if is_hotspot_active():
            logger.info("[Watchdog] Internet restored. Stopping emergency hotspot...")
            hotspot.stop_emergency_hotspot()
        return 0
    fails += 1
    if fails >= threshold:
        notify_network_status(False)
        _recover_offline()
    return fails


def _watchdog_loop(interval: float = 1.0, threshold: int = 5) -> None:
    fails = 0
    while _running:
        time.sleep(interval)
        if not _running:
            break
        try:
            fails = _watchdog_tick(fails, threshold)
        except Exception:
            logger.exception("[Watchdog] tick failed; continuing")

def start_wifi_watchdog(interval: float = 1.0) -> bool:
    global _watchdog_thread, _running

    if _running and _watchdog_thread and _watchdog_thread.is_alive(): return True
    _running = True
    _watchdog_thread = threading.Thread(target=_watchdog_loop, args=(interval,), name="WiFiWatchdog", daemon=True)
    _watchdog_thread.start()
    return True

def stop_wifi_watchdog() -> None:
    global _running, _watchdog_thread
    _running = False
    if _watchdog_thread and _watchdog_thread.is_alive(): _watchdog_thread.join(timeout=2.0)
    _watchdog_thread = None

def is_watchdog_running() -> bool:
    return bool(_running and _watchdog_thread and _watchdog_thread.is_alive())
