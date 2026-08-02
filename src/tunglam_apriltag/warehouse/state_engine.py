"""Slot-state orchestration and deterministic multi-camera evidence fusion."""

from __future__ import annotations

import threading
import time
from collections import defaultdict

from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.occupancy_fsm import (
    OccupancyPolicy,
    OccupancyState,
    SlotOccupancyFsm,
    SlotState,
)
from tunglam_apriltag.warehouse.registry import SlotRegistry


class SlotStateEngine:
    """Fuse latest per-camera evidence for each configured physical slot."""

    def __init__(self, registry: SlotRegistry, policy: OccupancyPolicy | None = None) -> None:
        self.registry = registry
        self.policy = policy or OccupancyPolicy()
        self._fsms = {
            slot.slot_id: SlotOccupancyFsm(slot.slot_id, self.policy)
            for slot in registry.slots
            if slot.monitored
        }
        self._evidence: dict[str, dict[str, SlotObservation]] = defaultdict(dict)
        self._states: dict[str, SlotState] = {}
        self._lock = threading.RLock()

    def record(
        self, observation: SlotObservation, *, healthy_camera_ids: tuple[str, ...]
    ) -> SlotState:
        with self._lock:
            slot = self.registry.by_id(observation.slot_id)
            if not slot.monitored:
                return self._unassigned_state(slot.slot_id)
            self._evidence[observation.slot_id][observation.camera_id] = observation
            relevant = tuple(
                view.camera_id for view in slot.views if view.camera_id in healthy_camera_ids
            )
            evidence = self._fresh_evidence(slot.slot_id, relevant, observation.processed_at)
            if evidence:
                visible = tuple(
                    item
                    for item in evidence
                    if item.visible
                    and item.decision_margin is not None
                    and item.decision_margin >= self.policy.minimum_decision_margin
                )
                fused_evidence = visible or evidence
            elif relevant:
                # A healthy but not-yet-observed camera cannot create missing
                # evidence.  Preserve the last safe state until a fresh cycle.
                return self.state(slot.slot_id) or self._unassigned_state(slot.slot_id)
            else:
                fused_evidence = ()
            state = self._fsms[slot.slot_id].apply(
                fused_evidence,
                healthy_camera_ids=relevant,
                now=observation.processed_at,
            )
            self._states[slot.slot_id] = state
            return state

    def camera_unhealthy(self, camera_id: str, *, healthy_camera_ids: tuple[str, ...]) -> None:
        now = time.monotonic()
        with self._lock:
            for slot, _view in self.registry.views_for_camera(camera_id):
                relevant = tuple(
                    view.camera_id for view in slot.views if view.camera_id in healthy_camera_ids
                )
                evidence = self._fresh_evidence(slot.slot_id, relevant, now)
                if relevant and not evidence:
                    continue
                self._states[slot.slot_id] = self._fsms[slot.slot_id].apply(
                    evidence,
                    healthy_camera_ids=relevant,
                    now=now,
                )

    def state(self, slot_id: str) -> SlotState | None:
        with self._lock:
            slot = self.registry.by_id(slot_id)
            if not slot.monitored:
                return self._unassigned_state(slot_id)
            return self._states.get(slot_id)

    def states(self) -> tuple[SlotState, ...]:
        with self._lock:
            return tuple(
                self.state(slot.slot_id)
                for slot in self.registry.slots
                if self.state(slot.slot_id) is not None
            )

    def _fresh_evidence(
        self, slot_id: str, camera_ids: tuple[str, ...], now: float
    ) -> tuple[SlotObservation, ...]:
        return tuple(
            item
            for camera_id in camera_ids
            if (item := self._evidence[slot_id].get(camera_id)) is not None
            and now - item.processed_at <= self.policy.camera_evidence_max_age_s
        )

    @staticmethod
    def _unassigned_state(slot_id: str) -> SlotState:
        return SlotState(
            slot_id=slot_id,
            state=OccupancyState.UNKNOWN,
            stable_state="UNKNOWN",
            confidence=0.0,
            reason="camera_unassigned",
            changed_at=0.0,
            last_observation_at=None,
            observation_age_ms=None,
            source_camera_ids=(),
        )
