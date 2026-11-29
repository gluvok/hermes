"""test_offline_queue.py — HERMES_OFFLINE_QUEUE: weigh while Wi-Fi is down; the outbox drain delivers later."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from src.config import config
from src.core.stability import ScaleStabilityMachine, ScaleState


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
