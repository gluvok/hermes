"""src.devices.wifi — Pure nmcli-based Wi-Fi & mobile captive portal management."""

from src.devices.wifi.connection import connect_to_wifi
from src.devices.wifi.connectivity import is_network_connected, is_wifi_connected
from src.devices.wifi.constants import DEFAULT_HOTSPOT_SSID
from src.devices.wifi.hotspot import (
    is_hotspot_active,
    start_emergency_hotspot,
    stop_emergency_hotspot,
)
from src.devices.wifi.scanner import scan_networks
from src.devices.wifi.watchdog import (
    is_watchdog_running,
    start_wifi_watchdog,
    stop_wifi_watchdog,
)

__all__ = [
    "DEFAULT_HOTSPOT_SSID",
    "connect_to_wifi",
    "is_hotspot_active",
    "is_network_connected",
    "is_watchdog_running",
    "is_wifi_connected",
    "scan_networks",
    "start_emergency_hotspot",
    "start_wifi_watchdog",
    "stop_emergency_hotspot",
    "stop_wifi_watchdog",
]
