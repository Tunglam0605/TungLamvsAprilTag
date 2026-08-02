"""Registry and occupancy-FSM tests using deterministic synthetic evidence."""

from __future__ import annotations

import pathlib

import pytest

from tunglam_apriltag.warehouse.event_store import WarehouseEventStore
from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.occupancy_fsm import (
    OccupancyPolicy,
    OccupancyState,
    SlotOccupancyFsm,
)
from tunglam_apriltag.warehouse.registry import SlotCameraView, SlotConfig, SlotRegistry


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


def test_state_event_writer_is_async_and_deduplicates_stable_state(
    tmp_path: pathlib.Path,
) -> None:
    store = WarehouseEventStore(tmp_path / "warehouse.db", queue_size=2)
    state = SlotOccupancyFsm("A01", OccupancyPolicy()).apply((), healthy_camera_ids=(), now=1.0)
    store.record_slot_transition(None, state)
    store.record_slot_transition(state, state)
    store.record_camera_health("cam-a", None, "stale", "camera_stale")
    store.flush()
    events = store.events()
    store.close()

    assert [event["type"] for event in events] == ["slot", "camera"]
