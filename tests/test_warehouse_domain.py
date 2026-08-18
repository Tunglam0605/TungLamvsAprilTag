"""Registry and occupancy-FSM tests using deterministic synthetic evidence."""

from __future__ import annotations

import pytest

from tunglam_apriltag.warehouse.models import WarehouseConfig
from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.occupancy_fsm import (
    OccupancyPolicy,
    OccupancyState,
    SlotOccupancyFsm,
)
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig, SlotRegistry
from tunglam_apriltag.warehouse.state_engine import SlotStateEngine


def _registry() -> SlotRegistry:
    return SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a", 0.1, 0.1, 0.2, 0.2),),
            )
        ],
        camera_ids=("cam-a",),
        rows=1,
        columns=1,
    )


def _observation(visible: bool, now: float) -> SlotObservation:
    return SlotObservation("A01", 4, "cam-a", visible, 80.0, 20.0, now, now, int(now), 0.0)


def _missing_observation(camera_id: str, now: float) -> SlotObservation:
    return SlotObservation("A01", 4, camera_id, False, None, None, now, now, int(now), 0.0)


def test_bit_match_visibility_does_not_require_apriltag_decision_margin() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
    )
    engine = SlotStateEngine(_registry(), policy)
    observation = SlotObservation(
        "A01",
        4,
        "cam-a",
        True,
        None,
        None,
        1.0,
        1.0,
        1,
        0.0,
        visibility_score=0.73,
    )

    state = engine.record(observation, healthy_camera_ids=("cam-a",))

    assert state.stable_state == "EMPTY"


def test_registry_rejects_duplicate_positions_unknown_camera_and_invalid_roi() -> None:
    with pytest.raises(ValueError, match="positions"):
        SlotRegistry(
            [
                SlotConfig("A01", 1, 1, 4, views=(SlotCameraView("cam-a"),)),
                SlotConfig("A02", 1, 1, 5, views=(SlotCameraView("cam-a"),)),
            ],
            camera_ids=("cam-a",),
            rows=1,
            columns=2,
        )
    with pytest.raises(ValueError, match="unknown camera"):
        SlotRegistry(
            [SlotConfig("A01", 1, 1, 4, views=(SlotCameraView("missing"),))],
            camera_ids=("cam-a",),
            rows=1,
            columns=1,
        )
    with pytest.raises(ValueError, match="ROI"):
        SlotRegistry(
            [SlotConfig("A01", 1, 1, 4, views=(SlotCameraView("cam-a", 0.9, 0, 0.2, 1),))],
            camera_ids=("cam-a",),
            rows=1,
            columns=1,
        )


def test_slot_view_requires_expected_tag_inside_its_own_roi() -> None:
    view = _registry().by_id("A01").views[0]
    assert view.contains(64, 48, 320, 240)
    assert not view.contains(300, 200, 320, 240)


def test_registry_allows_zero_one_or_multiple_cameras_per_slot() -> None:
    registry = SlotRegistry(
        [
            SlotConfig("A01", 1, 1, 4, views=()),
            SlotConfig("A02", 1, 2, 5, views=(SlotCameraView("cam-a"),)),
            SlotConfig(
                "A03",
                1,
                3,
                6,
                views=(SlotCameraView("cam-a"), SlotCameraView("cam-b")),
            ),
        ],
        camera_ids=("cam-a", "cam-b", "cam-c"),
        rows=1,
        columns=3,
    )

    assert not registry.by_id("A01").monitored
    assert [view.camera_id for view in registry.by_id("A02").views] == ["cam-a"]
    assert [view.camera_id for view in registry.by_id("A03").views] == ["cam-a", "cam-b"]


def test_fsm_debounces_visible_missing_fault_and_recovery() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=3,
        visible_window_frames=3,
        minimum_visible_votes=3,
        occupied_confirm_s=2.0,
        recovery_confirm_frames=2,
    )
    fsm = SlotOccupancyFsm("A01", policy)
    healthy = ("cam-a",)

    assert fsm.apply((), healthy_camera_ids=healthy, now=0).stable_state == "UNKNOWN"
    assert (
        fsm.apply((_observation(True, 1),), healthy_camera_ids=healthy, now=1).state
        is OccupancyState.EMPTY_CANDIDATE
    )
    assert (
        fsm.apply((_observation(True, 2),), healthy_camera_ids=healthy, now=2).state
        is OccupancyState.EMPTY_CANDIDATE
    )
    assert (
        fsm.apply((_observation(True, 3),), healthy_camera_ids=healthy, now=3).stable_state
        == "EMPTY"
    )
    assert (
        fsm.apply((_observation(False, 4),), healthy_camera_ids=healthy, now=4).state
        is OccupancyState.OCCUPIED_CANDIDATE
    )
    assert (
        fsm.apply((_observation(True, 5),), healthy_camera_ids=healthy, now=5).stable_state
        == "EMPTY"
    )
    assert (
        fsm.apply((_observation(False, 6),), healthy_camera_ids=healthy, now=6).state
        is OccupancyState.OCCUPIED_CANDIDATE
    )
    assert (
        fsm.apply((_observation(False, 9),), healthy_camera_ids=healthy, now=9).stable_state
        == "OCCUPIED"
    )
    assert fsm.apply((), healthy_camera_ids=(), now=10).stable_state == "FAULT"
    assert (
        fsm.apply((_observation(False, 11),), healthy_camera_ids=healthy, now=11).stable_state
        == "UNKNOWN"
    )
    assert (
        fsm.apply((_observation(True, 12),), healthy_camera_ids=healthy, now=12).state
        is OccupancyState.EMPTY_CANDIDATE
    )
    assert (
        fsm.apply((_observation(True, 13),), healthy_camera_ids=healthy, now=13).stable_state
        == "EMPTY"
    )


def test_legacy_unassigned_slot_remains_unknown() -> None:
    class Camera:
        camera_id = "cam-a"

        @staticmethod
        def accepts(_tag_id: int) -> bool:
            return False

    registry = SlotRegistry.from_legacy(
        WarehouseConfig(rows=1, columns=1, start_tag_id=4),
        (Camera(),),
    )
    engine = SlotStateEngine(registry)

    state = engine.state("R01C01")

    assert registry.by_id("R01C01").monitored is False
    assert state is not None
    assert state.stable_state == "UNKNOWN"
    assert state.reason == "camera_unassigned"


def test_occupied_state_is_sticky_while_tag_remains_missing() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        occupied_confirm_s=1.0,
        recovery_confirm_frames=2,
    )
    fsm = SlotOccupancyFsm("A01", policy)
    healthy = ("cam-a",)
    fsm.apply((_observation(True, 0.0),), healthy_camera_ids=healthy, now=0.0)
    fsm.apply((_observation(False, 1.0),), healthy_camera_ids=healthy, now=1.0)
    confirmed = fsm.apply((_observation(False, 2.0),), healthy_camera_ids=healthy, now=2.0)
    assert confirmed.stable_state == "OCCUPIED"

    for now in range(3, 103):
        state = fsm.apply(
            (_observation(False, float(now)),),
            healthy_camera_ids=healthy,
            now=float(now),
        )
        assert state.stable_state == "OCCUPIED"
        assert state.reason == "tag_missing_confirmed"

    recovering = fsm.apply((_observation(True, 103.0),), healthy_camera_ids=healthy, now=103.0)
    assert recovering.stable_state == "OCCUPIED"
    assert recovering.reason == "tag_visible_recovery"
    recovered = fsm.apply((_observation(True, 104.0),), healthy_camera_ids=healthy, now=104.0)
    assert recovered.stable_state == "EMPTY"


def test_fault_recovery_never_returns_directly_to_occupied() -> None:
    fsm = SlotOccupancyFsm("A01", OccupancyPolicy())
    assert fsm.apply((), healthy_camera_ids=(), now=1.0).stable_state == "FAULT"

    state = fsm.apply((_observation(False, 2.0),), healthy_camera_ids=("cam-a",), now=2.0)

    assert state.stable_state == "UNKNOWN"
    assert state.reason == "recovering_after_fault"


def test_multicamera_visible_evidence_wins_over_missing() -> None:
    registry = SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a"), SlotCameraView("cam-b")),
            )
        ],
        camera_ids=("cam-a", "cam-b"),
        rows=1,
        columns=1,
    )
    policy = OccupancyPolicy(
        empty_confirm_frames=1, minimum_visible_votes=1, visible_window_frames=1
    )
    engine = SlotStateEngine(registry, policy)
    healthy = ("cam-a", "cam-b")

    engine.record(_observation(True, 1.0), healthy_camera_ids=healthy)
    state = engine.record(_missing_observation("cam-b", 1.0), healthy_camera_ids=healthy)

    assert state.stable_state == "EMPTY"


def test_visible_camera_recovers_without_waiting_for_other_healthy_camera() -> None:
    registry = SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a"), SlotCameraView("cam-b")),
            )
        ],
        camera_ids=("cam-a", "cam-b"),
        rows=1,
        columns=1,
    )
    policy = OccupancyPolicy(
        empty_confirm_frames=2,
        recovery_confirm_frames=2,
        minimum_visible_votes=2,
        visible_window_frames=2,
    )
    engine = SlotStateEngine(registry, policy)
    engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=0.0)

    first = engine.record(_observation(True, 1.0), healthy_camera_ids=("cam-a", "cam-b"))
    second = engine.record(
        SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 2.0, 2.0, 2, 0.0),
        healthy_camera_ids=("cam-a", "cam-b"),
    )

    assert first.stable_state == "UNKNOWN"
    assert second.stable_state == "EMPTY"


def test_missing_tag_still_waits_for_every_healthy_camera() -> None:
    registry = SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a"), SlotCameraView("cam-b")),
            )
        ],
        camera_ids=("cam-a", "cam-b"),
        rows=1,
        columns=1,
    )
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
    )
    engine = SlotStateEngine(registry, policy)
    healthy = ("cam-a", "cam-b")
    engine.record(_observation(True, 1.0), healthy_camera_ids=healthy)

    state = engine.record(_missing_observation("cam-a", 2.0), healthy_camera_ids=healthy)

    assert state.stable_state == "EMPTY"


def test_legacy_registry_ignores_disabled_cameras() -> None:
    class Camera:
        def __init__(self, camera_id: str, enabled: bool) -> None:
            self.camera_id = camera_id
            self.enabled = enabled

        @staticmethod
        def accepts(_tag_id: int) -> bool:
            return True

    registry = SlotRegistry.from_legacy(
        WarehouseConfig(rows=1, columns=1, start_tag_id=4),
        (Camera("cam-off", False), Camera("cam-on", True)),
    )

    assert tuple(view.camera_id for view in registry.by_id("R01C01").views) == ("cam-on",)


def test_multicamera_fusion_is_callback_order_independent() -> None:
    registry = SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a"), SlotCameraView("cam-b")),
            )
        ],
        camera_ids=("cam-a", "cam-b"),
        rows=1,
        columns=1,
    )
    policy = OccupancyPolicy(
        empty_confirm_frames=1, minimum_visible_votes=1, visible_window_frames=1
    )
    states = []
    for observations in (
        (_observation(True, 1.0), _missing_observation("cam-b", 1.0)),
        (_missing_observation("cam-b", 1.0), _observation(True, 1.0)),
    ):
        engine = SlotStateEngine(registry, policy)
        for observation in observations:
            engine.record(observation, healthy_camera_ids=("cam-a", "cam-b"))
        states.append(engine.state("A01").stable_state)

    assert states == ["EMPTY", "EMPTY"]


def test_duplicate_observation_does_not_advance_fsm() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=3,
        minimum_visible_votes=3,
        visible_window_frames=5,
    )
    engine = SlotStateEngine(_registry(), policy)
    observation = _observation(True, 1.0)

    first = engine.record(observation, healthy_camera_ids=("cam-a",))
    duplicate = engine.record(observation, healthy_camera_ids=("cam-a",))

    assert first.stable_state == "UNKNOWN"
    assert duplicate.stable_state == "UNKNOWN"
    assert duplicate.changed_at == first.changed_at
    assert engine._fsms["A01"]._empty_frames == 1  # noqa: SLF001 - vote regression


def test_old_visible_evidence_is_not_recounted_by_other_camera_cycles() -> None:
    registry = SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a"), SlotCameraView("cam-b")),
            )
        ],
        camera_ids=("cam-a", "cam-b"),
        rows=1,
        columns=1,
    )
    policy = OccupancyPolicy(
        empty_confirm_frames=3,
        minimum_visible_votes=3,
        visible_window_frames=5,
        camera_evidence_max_age_s=1.0,
    )
    engine = SlotStateEngine(registry, policy)
    healthy = ("cam-a", "cam-b")
    engine.record(_observation(True, 1.0), healthy_camera_ids=healthy)
    state = engine.record(
        SlotObservation("A01", 4, "cam-b", False, None, None, 1.0, 1.0, 1, 0.0),
        healthy_camera_ids=healthy,
    )

    for sequence in range(2, 21):
        now = 1.0 + sequence / 100.0
        state = engine.record(
            SlotObservation("A01", 4, "cam-b", False, None, None, now, now, sequence, 0.0),
            healthy_camera_ids=healthy,
        )

    assert state.stable_state != "EMPTY"


def test_new_visible_frame_sequences_advance_confirmation() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=3,
        minimum_visible_votes=3,
        visible_window_frames=5,
    )
    engine = SlotStateEngine(_registry(), policy)

    for sequence in range(1, 4):
        now = float(sequence)
        state = engine.record(
            SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, now, now, sequence, 0.0),
            healthy_camera_ids=("cam-a",),
        )

    assert state.stable_state == "EMPTY"


def test_camera_fault_returns_slot_transition() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
    )
    engine = SlotStateEngine(_registry(), policy)
    engine.record(_observation(True, 1.0), healthy_camera_ids=("cam-a",))

    transitions = engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=2.0)

    assert len(transitions) == 1
    assert transitions[0].previous is not None
    assert transitions[0].previous.stable_state == "EMPTY"
    assert transitions[0].current.stable_state == "FAULT"
    assert engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=3.0) == ()


def test_geometry_invalid_view_becomes_fault_never_occupied() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        occupied_confirm_s=1.0,
    )
    engine = SlotStateEngine(_registry(), policy)
    assert engine.record(
        _observation(True, 1.0), healthy_camera_ids=("cam-a",)
    ).stable_state == "EMPTY"

    state = engine.view_unhealthy(
        "A01",
        "cam-a",
        healthy_camera_ids=("cam-a",),
        now=5.0,
    )

    assert state.stable_state == "FAULT"
    assert state.stable_state != "OCCUPIED"
    assert state.reason == "all_cameras_unhealthy"


def test_reconnected_camera_sequence_can_restore_visible_tag() -> None:
    registry = SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a"), SlotCameraView("cam-vp")),
            )
        ],
        camera_ids=("cam-a", "cam-vp"),
        rows=1,
        columns=1,
    )
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        occupied_confirm_s=1.0,
        recovery_confirm_frames=1,
    )
    engine = SlotStateEngine(registry, policy)
    visible = lambda camera, sequence, now: SlotObservation(  # noqa: E731
        "A01", 4, camera, True, 80.0, 20.0, now, now, sequence, 0.0
    )
    first = engine.record(visible("cam-vp", 50, 0.0), healthy_camera_ids=("cam-a", "cam-vp"))
    assert first.stable_state == "EMPTY"
    unhealthy = engine.camera_unhealthy("cam-vp", healthy_camera_ids=("cam-a",), now=0.1)
    assert unhealthy[-1].current.stable_state == "FAULT"
    assert engine.incomplete_camera_quorum("A01", now=1.0).stable_state == "FAULT"
    assert engine.incomplete_camera_quorum("A01", now=2.1).stable_state == "FAULT"

    recovered = engine.record(visible("cam-vp", 1, 2.2), healthy_camera_ids=("cam-a", "cam-vp"))

    assert recovered.stable_state == "EMPTY"
