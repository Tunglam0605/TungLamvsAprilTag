"""Regression tests for timing jitter versus sustained camera failure."""

from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.occupancy_fsm import OccupancyPolicy
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig, SlotRegistry
from tunglam_apriltag.warehouse.state_engine import SlotStateEngine


def _engine() -> SlotStateEngine:
    registry = SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a"),),
            )
        ],
        camera_ids=("cam-a",),
        rows=1,
        columns=1,
    )
    return SlotStateEngine(
        registry,
        OccupancyPolicy(
            empty_confirm_frames=1,
            minimum_visible_votes=1,
            visible_window_frames=1,
            camera_evidence_max_age_s=1.0,
        ),
    )


def _visible(now: float, sequence: int) -> SlotObservation:
    return SlotObservation(
        "A01", 4, "cam-a", True, 80.0, 20.0, now, now, sequence, 0.0
    )


def test_confirmed_empty_survives_one_stale_observation() -> None:
    engine = _engine()
    assert engine.record(_visible(1.0, 1), healthy_camera_ids=("cam-a",)).stable_state == "EMPTY"

    stale = SlotObservation(
        "A01",
        4,
        "cam-a",
        True,
        80.0,
        20.0,
        0.0,
        10.0,
        2,
        10_000.0,
    )
    state = engine.record(stale, healthy_camera_ids=("cam-a",))

    assert state.stable_state == "EMPTY"
    assert "cam-a" not in engine._evidence["A01"]  # noqa: SLF001


def test_sustained_camera_unhealthy_still_fails_safe() -> None:
    engine = _engine()
    engine.record(_visible(1.0, 1), healthy_camera_ids=("cam-a",))

    transitions = engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=5.0)

    assert len(transitions) == 1
    assert transitions[0].previous is not None
    assert transitions[0].previous.stable_state == "EMPTY"
    assert transitions[0].current.stable_state == "FAULT"
