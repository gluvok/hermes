"""test_offline_queue.py — HERMES_OFFLINE_QUEUE: weigh while Wi-Fi is down; the outbox drain delivers later."""
from __future__ import annotations

import threading
from unittest.mock import patch

import pytest

from src.config import config
from src.core import outbox
from src.core.stability import ScaleStabilityMachine, ScaleState, scale_state_machine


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


def _drain(result: tuple[bool, str | None, str | None, bool], rows: int = 2):
    for n in range(rows):
        outbox.enqueue(f"k{n}", "MH12AB1234", 100.0 + n, [])
    with patch("src.integrations.gluvok.transmit_entry_multipart", return_value=result), \
         patch("src.devices.led_controller.trigger_cloud_success") as blue:
        outbox.drain_once()
    return blue


def test_each_delivered_row_lights_blue_once() -> None:
    blue = _drain((True, "9", None, False))
    assert blue.call_count == 2
    assert outbox.next_row() is None


@pytest.mark.parametrize("err", ["HTTP 503: down", "HTTP 401: bad key", "HTTP 400: bad weight"])
def test_a_row_the_cloud_did_not_accept_stays_dark(err: str) -> None:
    blue = _drain((False, None, err, False))
    blue.assert_not_called()


@pytest.mark.parametrize(
    ("online", "state", "drains"),
    [
        (True, ScaleState.SCALE_IDLE, 1),
        (True, ScaleState.SCALE_STABLE_RECORDED, 1),
        (False, ScaleState.SCALE_IDLE, 0),
        (True, ScaleState.SCALE_STABILIZING, 0),
        (False, ScaleState.SCALE_STABILIZING, 0),
    ],
)
def test_drain_cycle_runs_only_when_online_and_not_measuring(
    monkeypatch: pytest.MonkeyPatch, online: bool, state: ScaleState, drains: int
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(scale_state_machine, "_is_online", online)
    monkeypatch.setattr(scale_state_machine, "state", state)
    monkeypatch.setattr(outbox, "drain_once", lambda stop=None: calls.append(1))
    stopped = threading.Event()
    stopped.set()  # one pass, then the loop's wait() returns True and it exits
    outbox._drain_loop(stopped)
    assert len(calls) == drains
