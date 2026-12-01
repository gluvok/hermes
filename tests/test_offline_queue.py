"""test_offline_queue.py — HERMES_OFFLINE_QUEUE: weigh while Wi-Fi is down; the outbox drain delivers later."""
from __future__ import annotations

import threading
from unittest.mock import patch

import pytest

from src.config import config
from src.core import outbox
from src.core.stability import ScaleStabilityMachine, ScaleState, scale_state_machine
from src.devices import led_controller
from src.devices.led import LEDColor


@pytest.fixture(autouse=True)
def _no_hardware(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.core.stability.session_manager.check_session_progress", lambda: None)
    monkeypatch.setattr("src.core.stability.session_manager.start_session", lambda: None)
    monkeypatch.setattr("src.devices.led_controller.set_active", lambda: None)
    monkeypatch.setattr("src.devices.led_controller.set_idle", lambda: None)


@pytest.mark.parametrize(("flag", "state"), [(True, ScaleState.SCALE_STABILIZING), (False, ScaleState.SCALE_IDLE)])
def test_offline_weighing_follows_the_flag(monkeypatch: pytest.MonkeyPatch, flag: bool, state: ScaleState) -> None:
    monkeypatch.setattr("src.core.stability.OFFLINE_QUEUE_ENABLED", flag)
    machine = ScaleStabilityMachine()
    machine._is_online = False
    machine.process_new_weight(config.weight_threshold + 1000.0)
    assert machine.state == state


@pytest.mark.parametrize(
    ("flag", "state", "resets"),
    [(True, ScaleState.SCALE_STABILIZING, 0), (False, ScaleState.SCALE_IDLE, 1)],
)
def test_wifi_drop_mid_weighment_aborts_only_without_the_flag(
    monkeypatch: pytest.MonkeyPatch, flag: bool, state: ScaleState, resets: int
) -> None:
    monkeypatch.setattr("src.core.stability.OFFLINE_QUEUE_ENABLED", flag)
    machine = ScaleStabilityMachine()
    machine.state = ScaleState.SCALE_STABILIZING
    with patch("src.core.stability.session_manager.reset_session") as reset_session:
        machine.set_network_status(False)
    assert machine.state == state
    assert reset_session.call_count == resets


def _drain(result: tuple[bool, str | None, str | None, bool], rows: int = 2) -> LEDColor:
    led_controller.set_network_status(True)
    for n in range(rows):
        outbox.enqueue(f"k{n}", "MH12AB1234", 100.0 + n, [])
    assert led_controller.current_color == LEDColor.CYAN
    with patch("src.integrations.gluvok.transmit_entry_multipart", return_value=result):
        outbox.drain_once()
    return led_controller.current_color


def test_led_is_cyan_while_rows_wait_and_green_once_all_are_delivered() -> None:
    assert _drain((True, "9", None, False)) == LEDColor.GREEN
    assert outbox.next_row() is None


@pytest.mark.parametrize("err", ["HTTP 503: down", "HTTP 401: bad key"])
def test_led_stays_cyan_while_the_cloud_keeps_refusing_a_row(err: str) -> None:
    assert _drain((False, None, err, False)) == LEDColor.CYAN


@pytest.mark.parametrize(("online", "drains"), [(True, 1), (False, 0)])
def test_drain_cycle_runs_only_when_online(monkeypatch: pytest.MonkeyPatch, online: bool, drains: int) -> None:
    calls: list[int] = []
    monkeypatch.setattr(scale_state_machine, "_is_online", online)
    monkeypatch.setattr(outbox.drain, "drain_once", lambda stop=None: calls.append(1))
    stopped = threading.Event()
    stopped.set()  # one pass, then the loop sees the stop and exits
    outbox.drain._drain_loop(stopped)
    assert len(calls) == drains


def test_coming_back_online_wakes_the_drain_once() -> None:
    machine = ScaleStabilityMachine()
    machine.set_network_status(False)
    with patch("src.core.outbox.wake_outbox_drain") as wake:
        machine.set_network_status(True)
        machine.set_network_status(True)  # the watchdog repeats the verdict every tick
    wake.assert_called_once()
