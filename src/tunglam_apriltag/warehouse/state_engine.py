"""Slot-state orchestration and deterministic multi-camera evidence fusion."""

from __future__ import annotations

import time
from collections import defaultdict

from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.occupancy_fsm import OccupancyPolicy, SlotOccupancyFsm, SlotState
from tunglam_apriltag.warehouse.registry import SlotRegistry


class SlotStateEngine:
    """Fuse latest per-camera evidence for each configured physical slot."""

    def __init__(self, registry: SlotRegistry, policy: OccupancyPolicy | None = None) -> None:
        self.registry = registry
        self.policy = policy or OccupancyPolicy()
        self._fsms = {
            slot.slot_id: SlotOccupancyFsm(slot.slot_id, self.policy) for slot in registry.slots
        }
        self._evidence: dict[str, dict[str, SlotObservation]] = defaultdict(dict)
        self._states: dict[str, SlotState] = {}

    def record(
        self, observation: SlotObservation, *, healthy_camera_ids: tuple[str, ...]
    ) -> SlotState:
        self._evidence[observation.slot_id][observation.camera_id] = observation
        slot = self.registry.by_id(observation.slot_id)
        relevant = tuple(
            view.camera_id for view in slot.views if view.camera_id in healthy_camera_ids
        )
        evidence = tuple(self._evidence[slot.slot_id].get(camera_id) for camera_id in relevant)
        state = self._fsms[slot.slot_id].apply(
            tuple(item for item in evidence if item is not None),
            healthy_camera_ids=relevant,
            now=observation.processed_at,
        )
        self._states[slot.slot_id] = state
        return state

    def camera_unhealthy(self, camera_id: str, *, healthy_camera_ids: tuple[str, ...]) -> None:
        now = time.monotonic()
        for slot, _view in self.registry.views_for_camera(camera_id):
            relevant = tuple(
                view.camera_id for view in slot.views if view.camera_id in healthy_camera_ids
            )
            self._states[slot.slot_id] = self._fsms[slot.slot_id].apply(
                tuple(self._evidence[slot.slot_id].values()),
                healthy_camera_ids=relevant,
                now=now,
            )

    def state(self, slot_id: str) -> SlotState | None:
        return self._states.get(slot_id)

    def states(self) -> tuple[SlotState, ...]:
        return tuple(
            self._states.get(slot.slot_id)
            for slot in self.registry.slots
            if slot.slot_id in self._states
        )
