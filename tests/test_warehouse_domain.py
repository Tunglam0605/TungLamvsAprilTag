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


def _two_camera_registry(*, include_unrelated: bool = False) -> SlotRegistry:
    camera_ids = ("cam-a", "cam-b", "cam-c") if include_unrelated else ("cam-a", "cam-b")
    return SlotRegistry(
        [
            SlotConfig(
                "A01",
                1,
                1,
                4,
                views=(SlotCameraView("cam-a"), SlotCameraView("cam-b")),
            )
        ],
        camera_ids=camera_ids,
        rows=1,
        columns=1,
    )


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
        empty_confirm_s=1.0,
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


def test_occupied_slot_retains_or_recovers_occupied_after_transient_fault() -> None:
    fsm = SlotOccupancyFsm("A01", OccupancyPolicy(empty_confirm_frames=2, occupied_confirm_s=2.0))
    healthy = ("cam-a",)

    # 1. Becomes EMPTY
    fsm.apply((_observation(True, 1.0),), healthy_camera_ids=healthy, now=1.0)
    confirmed_empty = fsm.apply((_observation(True, 2.0),), healthy_camera_ids=healthy, now=2.0)
    assert confirmed_empty.stable_state == "EMPTY"

    # 2. Goods placed -> becomes OCCUPIED
    fsm.apply((_observation(False, 3.0),), healthy_camera_ids=healthy, now=3.0)
    occupied = fsm.apply((_observation(False, 5.1),), healthy_camera_ids=healthy, now=5.1)
    assert occupied.stable_state == "OCCUPIED"

    # 3. Camera has a transient glitch / disconnect (FAULT)
    fault_state = fsm.apply((), healthy_camera_ids=(), now=6.0)
    assert fault_state.stable_state == "FAULT"

    # 4. Camera reconnects. Tag is STILL MISSING (goods are still there!).
    # It must not be permanently trapped in UNKNOWN!
    # After occupied_confirm_s of missing tag with healthy camera, it must return to OCCUPIED!
    fsm.apply((_observation(False, 7.0),), healthy_camera_ids=healthy, now=7.0)
    fsm.apply((_observation(False, 8.0),), healthy_camera_ids=healthy, now=8.0)
    recovered_occupied = fsm.apply((_observation(False, 9.5),), healthy_camera_ids=healthy, now=9.5)
    assert recovered_occupied.stable_state == "OCCUPIED"


def test_state_engine_occupied_slot_recovers_after_camera_reconnect() -> None:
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
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        occupied_confirm_s=1.0,
        minimum_visible_votes=1,
        visible_window_frames=1,
    )
    engine = SlotStateEngine(registry, policy)

    # 1. Becomes EMPTY
    engine.record(_observation(True, 1.0), healthy_camera_ids=("cam-a",))
    assert engine.state("A01").stable_state == "EMPTY"

    # 2. Becomes OCCUPIED
    engine.record(_missing_observation("cam-a", 2.0), healthy_camera_ids=("cam-a",))
    engine.record(_missing_observation("cam-a", 3.1), healthy_camera_ids=("cam-a",))
    assert engine.state("A01").stable_state == "OCCUPIED"

    # 3. Camera drops
    engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=4.0)
    assert engine.state("A01").stable_state == "FAULT"

    # 4. Camera reconnects and continues to report missing tag
    engine.record(_missing_observation("cam-a", 5.0), healthy_camera_ids=("cam-a",))
    engine.record(_missing_observation("cam-a", 6.2), healthy_camera_ids=("cam-a",))
    assert engine.state("A01").stable_state == "OCCUPIED"


def test_state_engine_initial_states_hydration() -> None:
    registry = SlotRegistry(
        [
            SlotConfig("A01", 1, 1, 4, views=(SlotCameraView("cam-a"),)),
            SlotConfig("A02", 1, 2, 5, views=(SlotCameraView("cam-a"),)),
        ],
        camera_ids=("cam-a",),
        rows=1,
        columns=2,
    )
    policy = OccupancyPolicy(
        empty_confirm_frames=2,
        occupied_confirm_s=1.0,
        empty_confirm_s=1.0,
        recovery_confirm_frames=2,
        minimum_visible_votes=1,
    )
    engine = SlotStateEngine(
        registry,
        policy,
        initial_states={"A01": "OCCUPIED", "A02": "EMPTY"},
    )
    # 1. Immediate state check verifies seeded states
    assert engine.state("A01").stable_state == "OCCUPIED"
    assert engine.state("A02").stable_state == "EMPTY"

    # 2. Tag missing on A01 continues to stay OCCUPIED
    s1 = engine.record(_missing_observation("cam-a", 1.0), healthy_camera_ids=("cam-a",))
    assert s1.stable_state == "OCCUPIED"

    # 3. Visible tag on A01 initiates recovery to EMPTY
    obs1 = SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 2.0, 2.0, 2, 0.0)
    obs2 = SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 3.0, 3.0, 3, 0.0)
    engine.record(obs1, healthy_camera_ids=("cam-a",))
    s2 = engine.record(obs2, healthy_camera_ids=("cam-a",))
    assert s2.stable_state == "EMPTY"


def test_occupied_to_empty_requires_full_debounce_duration() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=3,
        occupied_confirm_s=2.0,
        empty_confirm_s=2.0,
    )
    fsm = SlotOccupancyFsm("A01", policy, initial_state="OCCUPIED")
    healthy = ("cam-a",)

    assert fsm.snapshot("init", 0.0, healthy).stable_state == "OCCUPIED"

    # Frame 1 visible at t=10.0s (0s elapsed): candidate, still OCCUPIED
    s1 = fsm.apply((_observation(True, 10.0),), healthy_camera_ids=healthy, now=10.0)
    assert s1.state is OccupancyState.EMPTY_CANDIDATE
    assert s1.stable_state == "OCCUPIED"
    assert s1.reason == "tag_visible_recovery"

    # Frame 2 visible at t=10.5s (0.5s elapsed): candidate, still OCCUPIED
    s2 = fsm.apply((_observation(True, 10.5),), healthy_camera_ids=healthy, now=10.5)
    assert s2.state is OccupancyState.EMPTY_CANDIDATE
    assert s2.stable_state == "OCCUPIED"

    # Frame 3 visible at t=11.0s (1.0s elapsed):
    # empty_frames reached (3), but time < 2.0s: still OCCUPIED
    s3 = fsm.apply((_observation(True, 11.0),), healthy_camera_ids=healthy, now=11.0)
    assert s3.state is OccupancyState.EMPTY_CANDIDATE
    assert s3.stable_state == "OCCUPIED"

    # Frame 4 visible at t=11.9s (1.9s elapsed < 2.0s): still OCCUPIED
    s4 = fsm.apply((_observation(True, 11.9),), healthy_camera_ids=healthy, now=11.9)
    assert s4.state is OccupancyState.EMPTY_CANDIDATE
    assert s4.stable_state == "OCCUPIED"

    # Frame 5 visible at t=12.0s (2.0s elapsed >= 2.0s): confirms EMPTY!
    s5 = fsm.apply((_observation(True, 12.0),), healthy_camera_ids=healthy, now=12.0)
    assert s5.state is OccupancyState.EMPTY
    assert s5.stable_state == "EMPTY"
    assert s5.reason == "tag_visible_recovery"


def test_occupied_to_empty_glitch_before_debounce_cancels_recovery() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=3,
        occupied_confirm_s=2.0,
        empty_confirm_s=2.0,
    )
    fsm = SlotOccupancyFsm("A01", policy, initial_state="OCCUPIED")
    healthy = ("cam-a",)

    # Frame 1 visible at t=10.0s
    fsm.apply((_observation(True, 10.0),), healthy_camera_ids=healthy, now=10.0)
    # Frame 2 visible at t=10.5s
    fsm.apply((_observation(True, 10.5),), healthy_camera_ids=healthy, now=10.5)
    # Frame 3 visible at t=11.0s
    s3 = fsm.apply((_observation(True, 11.0),), healthy_camera_ids=healthy, now=11.0)
    assert s3.stable_state == "OCCUPIED"

    # At t=11.2s, tag goes missing (pallet moved back / reflection vanished)
    s4 = fsm.apply((_missing_observation("cam-a", 11.2),), healthy_camera_ids=healthy, now=11.2)
    assert s4.state is OccupancyState.OCCUPIED
    assert s4.stable_state == "OCCUPIED"
    assert s4.reason == "tag_missing_confirmed"

    # Subsequent missing tags continue to stay OCCUPIED
    s5 = fsm.apply((_missing_observation("cam-a", 13.0),), healthy_camera_ids=healthy, now=13.0)
    assert s5.stable_state == "OCCUPIED"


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


def test_unhealthy_camera_does_not_fault_slot_with_another_healthy_view() -> None:
    """A transient failure must not erase independent, proven camera coverage."""
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
    )
    engine = SlotStateEngine(_two_camera_registry(), policy)
    visible_from_b = SlotObservation(
        "A01", 4, "cam-b", True, 80.0, 20.0, 1.0, 1.0, 1, 0.0
    )
    assert engine.record(
        visible_from_b,
        healthy_camera_ids=("cam-a", "cam-b"),
    ).stable_state == "EMPTY"

    transitions = engine.camera_unhealthy(
        "cam-a",
        healthy_camera_ids=("cam-b",),
        now=1.1,
    )

    assert transitions == ()
    assert engine.state("A01").stable_state == "EMPTY"


def test_unhealthy_camera_faults_slot_without_remaining_healthy_view() -> None:
    """No surviving trusted view remains fail-safe and never implies occupancy."""
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
    )
    engine = SlotStateEngine(_two_camera_registry(), policy)
    visible_from_a = SlotObservation(
        "A01", 4, "cam-a", True, 80.0, 20.0, 1.0, 1.0, 1, 0.0
    )
    assert engine.record(
        visible_from_a,
        healthy_camera_ids=("cam-a",),
    ).stable_state == "EMPTY"

    transitions = engine.camera_unhealthy("cam-a", healthy_camera_ids=(), now=1.1)

    assert transitions[-1].current.stable_state == "FAULT"
    assert transitions[-1].current.stable_state != "OCCUPIED"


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
    assert unhealthy == ()
    assert engine.state("A01").stable_state == "EMPTY"
    assert engine.incomplete_camera_quorum("A01", now=1.0).stable_state == "FAULT"
    assert engine.incomplete_camera_quorum("A01", now=2.1).stable_state == "FAULT"

    recovered = engine.record(visible("cam-vp", 1, 2.2), healthy_camera_ids=("cam-a", "cam-vp"))

    assert recovered.stable_state == "EMPTY"


def test_incomplete_camera_quorum_preserves_fresh_visible_alternate_evidence() -> None:
    """A slow/disconnected view must not fault an EMPTY slot another view sees."""
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        camera_evidence_max_age_s=1.0,
    )
    engine = SlotStateEngine(_two_camera_registry(), policy)
    visible_from_a = SlotObservation(
        "A01", 4, "cam-a", True, 80.0, 20.0, 10.0, 10.0, 1, 0.0
    )

    assert engine.record(
        visible_from_a, healthy_camera_ids=("cam-a", "cam-b")
    ).stable_state == "EMPTY"

    # cam-b has become unavailable, but cam-a still has fresh positive
    # evidence for this exact slot.  The slot must retain EMPTY rather than
    # flashing FAULT while the unavailable camera reconnects.
    held = engine.incomplete_camera_quorum(
        "A01", now=10.2, healthy_camera_ids=("cam-a",)
    )

    assert held.stable_state == "EMPTY"
    assert held.reason == "alternate_camera_visible"


def test_incomplete_camera_quorum_preserves_confirmed_occupied_when_alternate_healthy() -> None:
    """An OCCUPIED slot must not flap to FAULT when a secondary camera reconnects."""
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        camera_evidence_max_age_s=1.0,
    )
    engine = SlotStateEngine(
        _two_camera_registry(), policy, initial_states={"A01": "OCCUPIED"}
    )
    missing = lambda camera, seq, now: SlotObservation(  # noqa: E731
        "A01", 4, camera, False, None, None, now, now, seq, 0.0
    )
    # Both cameras observe missing tag; slot confirms OCCUPIED
    state = engine.record(missing("cam-a", 1, 1.0), healthy_camera_ids=("cam-a", "cam-b"))
    state = engine.record(missing("cam-b", 1, 1.0), healthy_camera_ids=("cam-a", "cam-b"))
    assert state.stable_state == "OCCUPIED"

    # cam-b reconnects (healthy_camera_ids is only ("cam-a",))
    # cam-a is healthy and continues observing missing tag
    held = engine.incomplete_camera_quorum(
        "A01", now=1.2, healthy_camera_ids=("cam-a",)
    )
    assert held.stable_state == "OCCUPIED"
    assert held.reason == "retaining_occupied_during_incomplete_quorum"


def test_multicamera_concurrent_thread_processing_skew_does_not_fault_slot() -> None:
    """Slight timing skew between concurrent camera threads must not invalidate evidence."""
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        camera_evidence_max_age_s=1.0,
    )
    engine = SlotStateEngine(_two_camera_registry(), policy)
    healthy = ("cam-a", "cam-b")
    # cam-a finishes processing at t=10.050
    engine.record(
        SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 10.000, 10.050, 1, 50.0),
        healthy_camera_ids=healthy,
    )
    # cam-b finishes processing at t=10.040 (10ms earlier than cam-a's finished time)
    state = engine.record(
        SlotObservation("A01", 4, "cam-b", True, 80.0, 20.0, 10.000, 10.040, 1, 40.0),
        healthy_camera_ids=healthy,
    )
    assert state.stable_state == "EMPTY"
    assert "cam-a" in engine._evidence["A01"]  # noqa: SLF001
    assert "cam-b" in engine._evidence["A01"]  # noqa: SLF001





def test_view_evidence_reports_visible_camera_for_the_exact_slot() -> None:
    """The UI needs a per-slot answer, not merely a global camera health flag."""
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        camera_evidence_max_age_s=1.0,
    )
    engine = SlotStateEngine(_two_camera_registry(), policy)
    visible_from_a = SlotObservation(
        "A01", 4, "cam-a", True, 80.0, 20.0, 10.0, 10.0, 1, 0.0
    )
    engine.record(visible_from_a, healthy_camera_ids=("cam-a", "cam-b"))

    evidence = engine.view_evidence("A01", now=10.2)

    assert tuple(evidence) == ("cam-a",)
    assert evidence["cam-a"].visible is True


@pytest.mark.parametrize(
    ("captured_at", "processed_at", "frame_age_ms"),
    [
        (0.0, 10.0, 10_000.0),
        (10.0, 10.0, float("inf")),
        (10.0, 10.0, float("nan")),
        (float("nan"), 10.0, 0.0),
        (10.0, float("nan"), 0.0),
        (11.0, 10.0, 0.0),
        (0.0, 10.0, 0.0),
        (10.0, 10.0, 10_000.0),
    ],
)
def test_invalid_apriltag_timing_never_reaches_empty(
    captured_at: float,
    processed_at: float,
    frame_age_ms: float,
) -> None:
    engine = SlotStateEngine(_registry(), OccupancyPolicy(camera_evidence_max_age_s=1.0))

    for sequence in range(1, 5):
        state = engine.record(
            SlotObservation(
                "A01",
                4,
                "cam-a",
                True,
                80.0,
                20.0,
                captured_at,
                processed_at,
                sequence,
                frame_age_ms,
            ),
            healthy_camera_ids=("cam-a",),
        )
        assert state.stable_state != "EMPTY"

    assert engine.state("A01").stable_state == "FAULT"
    assert "cam-a" not in engine._evidence["A01"]  # noqa: SLF001
    assert not engine._applied_evidence_ids["A01"]  # noqa: SLF001


def test_stale_bit_match_timing_never_reaches_empty() -> None:
    engine = SlotStateEngine(_registry(), OccupancyPolicy(camera_evidence_max_age_s=1.0))

    for sequence in range(1, 5):
        state = engine.record(
            SlotObservation(
                "A01",
                4,
                "cam-a",
                True,
                None,
                None,
                0.0,
                10.0,
                sequence,
                10_000.0,
                visibility_score=1.0,
            ),
            healthy_camera_ids=("cam-a",),
        )
        assert state.stable_state != "EMPTY"


@pytest.mark.parametrize("age_s", [0.5, 1.0])
def test_fresh_and_exact_boundary_observations_still_confirm_empty(age_s: float) -> None:
    policy = OccupancyPolicy(camera_evidence_max_age_s=1.0)
    engine = SlotStateEngine(_registry(), policy)

    for sequence in range(1, 4):
        processed_at = 10.0 + sequence
        state = engine.record(
            SlotObservation(
                "A01",
                4,
                "cam-a",
                True,
                80.0,
                20.0,
                processed_at - age_s,
                processed_at,
                sequence,
                age_s * 1000.0,
            ),
            healthy_camera_ids=("cam-a",),
        )

    assert state.stable_state == "EMPTY"


def test_future_cached_evidence_is_removed_from_fusion_window() -> None:
    policy = OccupancyPolicy(camera_evidence_max_age_s=1.0)
    engine = SlotStateEngine(_two_camera_registry(), policy)
    healthy = ("cam-a", "cam-b")
    engine.record(
        SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 11.0, 11.0, 1, 0.0),
        healthy_camera_ids=healthy,
    )

    state = engine.record(
        SlotObservation("A01", 4, "cam-b", False, None, None, 10.0, 10.0, 1, 0.0),
        healthy_camera_ids=healthy,
    )

    assert state.stable_state != "EMPTY"
    assert "cam-a" not in engine._evidence["A01"]  # noqa: SLF001


def test_stale_view_does_not_block_fresh_positive_camera_or_complete_negative_quorum() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=2,
        recovery_confirm_frames=2,
        minimum_visible_votes=2,
        visible_window_frames=2,
        occupied_confirm_s=1.0,
        camera_evidence_max_age_s=1.0,
    )
    healthy = ("cam-a", "cam-b")

    positive = SlotStateEngine(_two_camera_registry(), policy)
    stale = SlotObservation(
        "A01", 4, "cam-a", True, 80.0, 20.0, 0.0, 10.0, 1, 10_000.0
    )
    assert positive.record(stale, healthy_camera_ids=healthy).stable_state == "FAULT"
    for sequence in (1, 2):
        now = 11.0 + sequence
        recovered = positive.record(
            SlotObservation(
                "A01", 4, "cam-b", True, 80.0, 20.0, now, now, sequence, 0.0
            ),
            healthy_camera_ids=healthy,
        )
    assert recovered.stable_state == "EMPTY"

    negative = SlotStateEngine(_two_camera_registry(), policy)
    stale_missing = SlotObservation(
        "A01", 4, "cam-a", False, None, None, 0.0, 10.0, 1, 10_000.0
    )
    assert negative.record(stale_missing, healthy_camera_ids=healthy).stable_state == "FAULT"
    for sequence, now in enumerate((11.0, 13.0, 15.0), start=1):
        state = negative.record(
            SlotObservation(
                "A01", 4, "cam-b", False, None, None, now, now, sequence, 0.0
            ),
            healthy_camera_ids=healthy,
        )
    assert state.stable_state != "OCCUPIED"


def test_unrelated_stale_camera_does_not_affect_slot() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
    )
    engine = SlotStateEngine(_two_camera_registry(include_unrelated=True), policy)
    healthy = ("cam-a", "cam-b", "cam-c")
    fresh = SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 1.0, 1.0, 1, 0.0)
    assert engine.record(fresh, healthy_camera_ids=healthy).stable_state == "EMPTY"

    unrelated = SlotObservation(
        "A01", 4, "cam-c", True, 80.0, 20.0, 0.0, 10.0, 1, 10_000.0
    )
    assert engine.record(unrelated, healthy_camera_ids=healthy).stable_state == "EMPTY"


def test_invalid_observation_removes_previous_positive_and_negative_evidence() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=3,
        minimum_visible_votes=3,
        visible_window_frames=3,
        occupied_confirm_s=1.0,
        camera_evidence_max_age_s=1.0,
    )
    healthy = ("cam-a", "cam-b")
    engine = SlotStateEngine(_two_camera_registry(), policy)
    engine.record(
        SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 1.0, 1.0, 1, 0.0),
        healthy_camera_ids=healthy,
    )
    engine.record(
        SlotObservation(
            "A01", 4, "cam-a", True, 80.0, 20.0, 0.0, 10.0, 2, 10_000.0
        ),
        healthy_camera_ids=healthy,
    )
    assert "cam-a" not in engine._evidence["A01"]  # noqa: SLF001

    negative = SlotStateEngine(_two_camera_registry(), policy)
    negative.record(
        SlotObservation("A01", 4, "cam-a", False, None, None, 1.0, 1.0, 1, 0.0),
        healthy_camera_ids=healthy,
    )
    negative.record(
        SlotObservation("A01", 4, "cam-a", False, None, None, 0.0, 10.0, 2, 10_000.0),
        healthy_camera_ids=healthy,
    )
    assert "cam-a" not in negative._evidence["A01"]  # noqa: SLF001
    assert not any(identity[0] == "cam-a" for identity in negative._applied_evidence_ids["A01"])  # noqa: SLF001


def test_incomplete_camera_quorum_retains_empty_when_other_camera_healthy() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        occupied_confirm_s=1.0,
    )
    healthy = ("cam-a", "cam-b")
    engine = SlotStateEngine(_two_camera_registry(), policy)
    engine.record(
        SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 1.0, 1.0, 1, 0.0),
        healthy_camera_ids=healthy,
    )
    assert engine.state("A01").stable_state == "EMPTY"

    retained = engine.incomplete_camera_quorum(
        "A01", healthy_camera_ids=("cam-a",), now=1.5
    )
    assert retained.stable_state == "EMPTY"
    assert retained.reason == "alternate_camera_visible"


def test_incomplete_camera_quorum_retains_occupied_when_other_camera_healthy() -> None:
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        minimum_visible_votes=1,
        visible_window_frames=1,
        occupied_confirm_s=0.5,
    )
    healthy = ("cam-a", "cam-b")
    engine = SlotStateEngine(_two_camera_registry(), policy)
    # 1. Confirm EMPTY first
    engine.record(
        SlotObservation("A01", 4, "cam-a", True, 80.0, 20.0, 1.0, 1.0, 1, 0.0),
        healthy_camera_ids=healthy,
    )
    assert engine.state("A01").stable_state == "EMPTY"

    # 2. Tag missing on both cameras past occupied_confirm_s
    engine.record(
        SlotObservation("A01", 4, "cam-a", False, None, None, 2.0, 2.0, 2, 0.0),
        healthy_camera_ids=healthy,
    )
    engine.record(
        SlotObservation("A01", 4, "cam-b", False, None, None, 2.0, 2.0, 2, 0.0),
        healthy_camera_ids=healthy,
    )
    engine.record(
        SlotObservation("A01", 4, "cam-a", False, None, None, 3.0, 3.0, 3, 0.0),
        healthy_camera_ids=healthy,
    )
    engine.record(
        SlotObservation("A01", 4, "cam-b", False, None, None, 3.0, 3.0, 3, 0.0),
        healthy_camera_ids=healthy,
    )
    assert engine.state("A01").stable_state == "OCCUPIED"

    # 3. One camera drops (reconnecting), quorum becomes incomplete
    retained = engine.incomplete_camera_quorum(
        "A01", healthy_camera_ids=("cam-a",), now=3.5
    )
    assert retained.stable_state == "OCCUPIED"
    assert retained.reason == "retaining_occupied_during_incomplete_quorum"


def test_camera_unhealthy_retains_stable_state_when_eligible_slot_provided() -> None:
    """When temporary camera disconnect occurs in production,
    retain stable EMPTY/OCCUPIED without faulting.
    """
    policy = OccupancyPolicy(
        empty_confirm_frames=1,
        occupied_confirm_s=1.0,
        minimum_visible_votes=1,
        visible_window_frames=1,
    )
    engine = SlotStateEngine(_registry(), policy)
    engine.record(_observation(True, 1.0), healthy_camera_ids=("cam-a",))
    assert engine.state("A01").stable_state == "EMPTY"

    transitions = engine.camera_unhealthy(
        "cam-a",
        healthy_camera_ids=(),
        now=2.0,
        eligible_slot_ids=frozenset(["A01"]),
    )
    assert transitions == ()
    assert engine.state("A01").stable_state == "EMPTY"
    assert engine.state("A01").reason == "retaining_empty_during_camera_offline"



