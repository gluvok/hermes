"""A session's data must survive, and stay separate from, the next truck's session."""
from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

import pytest

from src.core.session import SessionPhase, WeighbridgeSessionManager


@pytest.fixture
def sm() -> Generator[WeighbridgeSessionManager]:
    manager = WeighbridgeSessionManager()
    yield manager
    manager.reset_session()


def test_reset_between_completion_and_packaging_keeps_the_weighment(sm: WeighbridgeSessionManager) -> None:
    sm.start_session()
    sm.phase = SessionPhase.PHASE_POST_STABILITY
    sm.stable_weight = 18540.0
    sm._anpr_plates.append("MH12AB1234")
    sm._post_stability_start_time = 0.0  # the 5 s timer expired long ago

    # The truck drives off (UART thread resets the session) while the packager is still waiting.
    def truck_leaves(*_args: object, **_kwargs: object) -> None:
        sm.reset_session()

    with patch("src.core.session.packaging.concurrent.futures.wait", side_effect=truck_leaves):
        package = sm.check_session_progress()

    assert package is not None
    assert package["weight"] == 18540.0
    assert package["anpr_plate"] == "MH12AB1234"
    assert str(package["session_id"]).startswith("SESS_")
    assert sm.phase == SessionPhase.PHASE_IDLE


def test_fleet_capture_that_outlives_its_session_does_not_reach_the_next(sm: WeighbridgeSessionManager) -> None:
    sm.start_session()
    old_sid, old_target = sm.session_id, sm._fleet_snapshots
    sm.reset_session()
    sm.start_session()

    with patch("src.core.session.fleet_capture.capture_all_camera_snapshots", return_value={"aux_1": b"old-truck"}):
        sm._capture_all_cameras_in_background(old_sid, old_target)

    assert sm._fleet_snapshots == {}
    assert old_target == {"aux_1": b"old-truck"}


def test_anpr_frames_that_arrive_after_the_truck_left_are_dropped(sm: WeighbridgeSessionManager) -> None:
    sm.start_session()
    old_sid = sm.session_id

    def slow_cameras() -> list[tuple[int, str, bytes]]:
        sm.reset_session()  # the old truck leaves and the next one drives on while the cameras answer
        sm.start_session()
        return [(1, "http://cam", b"old-truck-frame")]

    with (
        patch("src.core.session.anpr_sampling.capture_anpr_snapshots", side_effect=slow_cameras),
        patch("src.core.session.anpr_sampling.dispatch_anpr_batch") as dispatch,
    ):
        assert sm._capture_and_record_anpr_sample(wait=False, session_id=old_sid) == []

    dispatch.assert_not_called()
    assert sm._anpr_frame_buffers == {}
