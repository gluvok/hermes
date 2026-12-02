"""The watchdog must find its way back from the hotspot without a human."""
from __future__ import annotations

from unittest.mock import Mock

import pytest

from src.devices.wifi import watchdog


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(watchdog, "is_watchdog_suspended", lambda: False)
    monkeypatch.setattr(watchdog, "is_nmcli_busy", lambda: False)
    monkeypatch.setattr(watchdog, "is_network_connected", lambda: False)
    monkeypatch.setattr(watchdog, "notify_network_status", lambda online: None)
    monkeypatch.setattr(watchdog, "_last_hotspot_start", float("-inf"))
    monkeypatch.setattr(watchdog, "_last_saved_wifi_try", float("-inf"))
    return monkeypatch


def test_hotspot_rejoins_a_saved_network_that_is_back_in_range(offline: pytest.MonkeyPatch) -> None:
    connect = Mock(return_value=(True, "ok"))
    offline.setattr(watchdog, "is_hotspot_active", lambda: True)
    offline.setattr(watchdog, "scan_networks", lambda: [{"ssid": "Neighbour"}, {"ssid": "Plant_5G"}])
    offline.setattr(watchdog, "get_saved_wifi_networks", lambda: [{"ssid": "Old_Site"}, {"ssid": "Plant_5G"}])
    offline.setattr(watchdog, "get_wifi_password", lambda ssid: f"pw-for-{ssid}")
    offline.setattr(watchdog, "connect_to_wifi", connect)

    watchdog._watchdog_tick(4, 5)
    connect.assert_called_once_with("Plant_5G", "pw-for-Plant_5G")

    watchdog._watchdog_tick(5, 5)  # throttled: the hotspot is not dropped again on the very next tick
    connect.assert_called_once()


def test_hotspot_stays_up_when_no_saved_network_is_visible(offline: pytest.MonkeyPatch) -> None:
    connect = Mock()
    offline.setattr(watchdog, "is_hotspot_active", lambda: True)
    offline.setattr(watchdog, "scan_networks", lambda: [{"ssid": "Neighbour"}])
    offline.setattr(watchdog, "get_saved_wifi_networks", lambda: [{"ssid": "Plant_5G"}])
    offline.setattr(watchdog, "connect_to_wifi", connect)

    watchdog._watchdog_tick(4, 5)
    connect.assert_not_called()


def test_a_hotspot_that_will_not_start_is_not_retried_every_tick(offline: pytest.MonkeyPatch) -> None:
    start = Mock(return_value=False)
    offline.setattr(watchdog, "is_hotspot_active", lambda: False)
    offline.setattr(watchdog.hotspot, "start_emergency_hotspot", start)

    for fails in range(4, 10):
        watchdog._watchdog_tick(fails, 5)
    start.assert_called_once()

    offline.setattr(watchdog, "is_network_connected", lambda: True)
    watchdog._watchdog_tick(9, 5)  # back online: the throttle resets
    offline.setattr(watchdog, "is_network_connected", lambda: False)
    watchdog._watchdog_tick(4, 5)
    assert start.call_count == 2
