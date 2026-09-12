"""Slot-state orchestration and deterministic multi-camera evidence fusion."""

from __future__ import annotations

import dataclasses
import math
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


@dataclasses.dataclass(frozen=True)
class SlotTransition:
    """One stable warehouse-state change produced by the domain engine."""

    previous: SlotState | None
    current: SlotState


class SlotStateEngine:
    """Fuse fresh evidence once per camera frame for each physical slot."""

    def __init__(
        self,
        registry: SlotRegistry,
        policy: OccupancyPolicy | None = None,
        initial_states: dict[str, str] | None = None,
    ) -> None:
        """Create one FSM and evidence buffer for every monitored slot."""
        self.registry = registry
        self.policy = policy or OccupancyPolicy()
        initial_states = initial_states or {}
        self._fsms = {
            slot.slot_id: SlotOccupancyFsm(
                slot.slot_id, self.policy, initial_state=initial_states.get(slot.slot_id)
            )
            for slot in registry.slots
            if slot.monitored
        }
        self._evidence: dict[str, dict[str, SlotObservation]] = defaultdict(dict)
        self._states: dict[str, SlotState] = {}
        for slot_id, fsm in self._fsms.items():
            if slot_id in initial_states:
                self._states[slot_id] = fsm.snapshot("initial_seeded", 0.0, ())
        self._last_applied_signatures: dict[str, tuple[tuple[str, int], ...]] = {}
        self._applied_evidence_ids: dict[str, set[tuple[str, int]]] = defaultdict(set)
        self._untrustworthy_views: dict[str, set[str]] = defaultdict(set)
        self._lock = threading.RLock()

    def record(
        self, observation: SlotObservation, *, healthy_camera_ids: tuple[str, ...]
    ) -> SlotState:
        """Apply at most one aggregate vote for newly received frame identities."""
        with self._lock:
            slot = self.registry.by_id(observation.slot_id)
            if not slot.monitored:
                return self._unassigned_state(slot.slot_id)

            assigned_camera_ids = {view.camera_id for view in slot.views}
            relevant = tuple(
                view.camera_id for view in slot.views if view.camera_id in healthy_camera_ids
            )
            if observation.camera_id not in assigned_camera_ids:
                return self._current_or_snapshot(
                    slot.slot_id, observation.processed_at, relevant
                )
            if (
                observation.camera_id not in relevant
                or not observation.is_trustworthy(self.policy.camera_evidence_max_age_s)
            ):
                return self._invalidate_observation(
                    slot.slot_id,
                    observation.camera_id,
                    now=observation.processed_at,
                )

            self._untrustworthy_views[slot.slot_id].discard(observation.camera_id)

            previous_evidence = self._evidence[slot.slot_id].get(observation.camera_id)
            if (
                previous_evidence is None
                or observation.frame_sequence >= previous_evidence.frame_sequence
            ):
                self._evidence[slot.slot_id][observation.camera_id] = observation

            for camera_id in relevant:
                buffered = self._evidence[slot.slot_id].get(camera_id)
                if buffered is None:
                    continue
                if not buffered.is_trustworthy(self.policy.camera_evidence_max_age_s):
                    self._evidence[slot.slot_id].pop(camera_id, None)
                    return self._current_or_snapshot(
                        slot.slot_id,
                        observation.processed_at,
                        relevant,
                    )
                fusion_delta = observation.processed_at - buffered.processed_at
                if (
                    not math.isfinite(fusion_delta)
                    or fusion_delta < -self.policy.camera_evidence_max_age_s + 1e-6
                ):
                    self._evidence[slot.slot_id].pop(camera_id, None)
                    return self._current_or_snapshot(
                        slot.slot_id,
                        observation.processed_at,
                        relevant,
                    )

            evidence = self._fresh_evidence(slot.slot_id, relevant, observation.processed_at)
            signature = self._signature(evidence)
            if signature == self._last_applied_signatures.get(slot.slot_id):
                return self._current_or_snapshot(slot.slot_id, observation.processed_at, relevant)
            self._last_applied_signatures[slot.slot_id] = signature

            applied = self._applied_evidence_ids[slot.slot_id]
            new_evidence = tuple(
                item for item in evidence if (item.camera_id, item.frame_sequence) not in applied
            )
            if not new_evidence and relevant:
                return self._current_or_snapshot(slot.slot_id, observation.processed_at, relevant)

            new_visible = self._visible_evidence(new_evidence)
            any_visible = self._visible_evidence(evidence)
            if new_visible:
                # Seeing the expected tag is positive evidence from one healthy
                # camera.  It must recover a slot without waiting for slower
                # cameras to produce a frame in the same freshness window.
                fused = self._aggregate(new_visible)
            elif len(evidence) != len(relevant) or any_visible:
                # Missing-tag evidence is only safe when every currently
                # healthy camera has supplied a fresh frame and none sees it.
                return self._current_or_snapshot(slot.slot_id, observation.processed_at, relevant)
            else:
                fused = self._aggregate(new_evidence)
            current = self._fsms[slot.slot_id].apply(
                (fused,) if fused is not None else (),
                healthy_camera_ids=relevant,
                now=observation.processed_at,
            )
            self._states[slot.slot_id] = current
            applied.update((item.camera_id, item.frame_sequence) for item in new_evidence)
            applied.intersection_update(self._signature(evidence))
            return current

    def camera_unhealthy(
        self,
        camera_id: str,
        *,
        healthy_camera_ids: tuple[str, ...],
        now: float | None = None,
        eligible_slot_ids: frozenset[str] | None = None,
    ) -> tuple[SlotTransition, ...]:
        """Apply unsafe camera state and return only stable-state transitions."""
        current_time = time.monotonic() if now is None else now
        transitions: list[SlotTransition] = []
        with self._lock:
            for slot, _view in self.registry.views_for_camera(camera_id):
                if eligible_slot_ids is not None and slot.slot_id not in eligible_slot_ids:
                    continue
                # A reconnect can recreate a worker and restart its frame
                # sequence at one. Discard its previous evidence so the first
                # post-reconnect frame is never rejected as an old frame.
                self._evidence[slot.slot_id].pop(camera_id, None)
                self._untrustworthy_views[slot.slot_id].add(camera_id)
                self._last_applied_signatures.pop(slot.slot_id, None)
                self._applied_evidence_ids[slot.slot_id] = {
                    identity
                    for identity in self._applied_evidence_ids[slot.slot_id]
                    if identity[0] != camera_id
                }
                previous = self._states.get(slot.slot_id)
                relevant = tuple(
                    view.camera_id
                    for view in slot.views
                    if view.camera_id in healthy_camera_ids and view.camera_id != camera_id
                )
                if relevant:
                    current = self._current_or_snapshot(slot.slot_id, current_time, relevant)
                elif (
                    eligible_slot_ids is not None
                    and previous is not None
                    and previous.stable_state in {"OCCUPIED", "EMPTY"}
                ):
                    reason = (
                        "retaining_occupied_during_camera_offline"
                        if previous.stable_state == "OCCUPIED"
                        else "retaining_empty_during_camera_offline"
                    )
                    current = self._fsms[slot.slot_id].snapshot(reason, current_time, ())
                    self._states[slot.slot_id] = current
                else:
                    current = self._fsms[slot.slot_id].apply(
                        (), healthy_camera_ids=(), now=current_time
                    )
                    self._states[slot.slot_id] = current
                if previous is None or previous.stable_state != current.stable_state:
                    transitions.append(SlotTransition(previous, current))

        return tuple(transitions)

    def incomplete_camera_quorum(
        self,
        slot_id: str,
        *,
        now: float,
        healthy_camera_ids: tuple[str, ...] = (),
    ) -> SlotState:
        """Fail safe only when no healthy view still has fresh positive evidence.

        A negative frame cannot prove occupancy while another required view is
        unavailable.  It must also not discard a fresh, positive observation
        from a proven healthy alternate camera: doing so produces a visible
        FAULT flash even though that camera continues to see this exact tag.
        """
        with self._lock:
            self._last_applied_signatures.pop(slot_id, None)
            slot = self.registry.by_id(slot_id)
            relevant = tuple(
                view.camera_id
                for view in slot.views
                if view.camera_id in healthy_camera_ids
            )
            visible = self._visible_evidence(
                self._fresh_evidence(slot_id, relevant, now)
            )
            if visible:
                current = self._fsms[slot_id].snapshot(
                    "alternate_camera_visible",
                    now,
                    tuple(item.camera_id for item in visible),
                )
                self._states[slot_id] = current
                return current
            if relevant:
                fsm = self._fsms[slot_id]
                previous = self._states.get(slot_id)
                if (
                    (previous is not None and previous.stable_state == "OCCUPIED")
                    or fsm._was_occupied_before_fault
                    or fsm._has_confirmed_occupancy
                ):
                    reason = "retaining_occupied_during_incomplete_quorum"
                elif previous is not None and previous.stable_state == "EMPTY":
                    reason = "retaining_empty_during_incomplete_quorum"
                else:
                    reason = "incomplete_camera_quorum"
                current = fsm.snapshot(reason, now, relevant)
                self._states[slot_id] = current
                return current
            current = self._fsms[slot_id].apply(
                (), healthy_camera_ids=(), now=now
            )
            self._states[slot_id] = current
            return current

    def view_unhealthy(
        self,
        slot_id: str,
        camera_id: str,
        *,
        healthy_camera_ids: tuple[str, ...],
        now: float,
    ) -> SlotState:
        """Invalidate one camera/slot view without inferring occupied.

        Geometry drift belongs to a view, not necessarily the whole camera.
        Removing its evidence prevents a displaced marker from starting the
        missing-tag timer. Another healthy camera may still confirm EMPTY; if
        no trustworthy view remains, the safe result is FAULT.
        """
        with self._lock:
            slot = self.registry.by_id(slot_id)
            self._evidence[slot_id].pop(camera_id, None)
            self._untrustworthy_views[slot_id].add(camera_id)
            self._last_applied_signatures.pop(slot_id, None)
            self._applied_evidence_ids[slot_id] = {
                identity
                for identity in self._applied_evidence_ids[slot_id]
                if identity[0] != camera_id
            }
            relevant = tuple(
                view.camera_id
                for view in slot.views
                if view.camera_id in healthy_camera_ids and view.camera_id != camera_id
            )
            if relevant:
                return self._current_or_snapshot(slot_id, now, relevant)
            current = self._fsms[slot_id].apply(
                (), healthy_camera_ids=(), now=now
            )
            self._states[slot_id] = current
            return current

    def state(self, slot_id: str) -> SlotState | None:
        """Return the latest state, including UNKNOWN for unassigned slots."""
        with self._lock:
            slot = self.registry.by_id(slot_id)
            if not slot.monitored:
                return self._unassigned_state(slot_id)
            return self._states.get(slot_id)

    def states(self) -> tuple[SlotState, ...]:
        """Return latest available states in configured registry order."""
        with self._lock:
            states: list[SlotState] = []
            for slot in self.registry.slots:
                state = (
                    self._unassigned_state(slot.slot_id)
                    if not slot.monitored
                    else self._states.get(slot.slot_id)
                )
                if state is not None:
                    states.append(state)
            return tuple(states)

    def view_evidence(self, slot_id: str, *, now: float) -> dict[str, SlotObservation]:
        """Return fresh, per-camera evidence for one physical slot.

        This is diagnostics only.  It never creates a vote or changes the FSM,
        so a WebUI refresh cannot affect the warehouse decision.
        """
        with self._lock:
            slot = self.registry.by_id(slot_id)
            camera_ids = tuple(view.camera_id for view in slot.views)
            return {
                observation.camera_id: observation
                for observation in self._fresh_evidence(slot_id, camera_ids, now)
            }

    def _current_or_snapshot(
        self, slot_id: str, now: float, healthy_camera_ids: tuple[str, ...]
    ) -> SlotState:
        return self._states.get(slot_id) or self._fsms[slot_id].snapshot(
            "insufficient_observations", now, healthy_camera_ids
        )

    def _fresh_evidence(
        self, slot_id: str, camera_ids: tuple[str, ...], now: float
    ) -> tuple[SlotObservation, ...]:
        """Select trustworthy evidence inside the finite, forward-only fusion window."""
        if not isinstance(now, (int, float)) or isinstance(now, bool):
            return ()
        current_time = float(now)
        if not math.isfinite(current_time):
            return ()
        fresh: list[SlotObservation] = []
        for camera_id in camera_ids:
            item = self._evidence[slot_id].get(camera_id)
            if item is None:
                continue
            delta = current_time - item.processed_at
            if (
                not item.is_trustworthy(self.policy.camera_evidence_max_age_s)
                or not math.isfinite(delta)
                or delta < -self.policy.camera_evidence_max_age_s + 1e-6
                or delta > self.policy.camera_evidence_max_age_s
            ):
                self._evidence[slot_id].pop(camera_id, None)
                continue
            fresh.append(item)
        return tuple(fresh)

    def _invalidate_observation(
        self,
        slot_id: str,
        camera_id: str,
        *,
        now: float,
    ) -> SlotState:
        """Remove malformed timing evidence and fail safe before the occupancy FSM."""
        safe_now = (
            float(now)
            if isinstance(now, (int, float))
            and not isinstance(now, bool)
            and math.isfinite(float(now))
            else time.monotonic()
        )
        self._evidence[slot_id].pop(camera_id, None)
        self._last_applied_signatures.pop(slot_id, None)
        self._applied_evidence_ids[slot_id] = {
            identity
            for identity in self._applied_evidence_ids[slot_id]
            if identity[0] != camera_id
        }
        already_untrustworthy = camera_id in self._untrustworthy_views[slot_id]
        self._untrustworthy_views[slot_id].add(camera_id)
        previous = self._states.get(slot_id)
        if already_untrustworthy or (
            previous is not None and previous.stable_state in {"OCCUPIED", "EMPTY"}
        ):
            return self._current_or_snapshot(slot_id, safe_now, ())
        current = self._fsms[slot_id].apply((), healthy_camera_ids=(), now=safe_now)
        self._states[slot_id] = current
        return current

    @staticmethod
    def _signature(evidence: tuple[SlotObservation, ...]) -> tuple[tuple[str, int], ...]:
        return tuple(sorted((item.camera_id, item.frame_sequence) for item in evidence))

    def _aggregate(self, evidence: tuple[SlotObservation, ...]) -> SlotObservation | None:
        """Collapse multi-camera evidence into one deterministic FSM input."""
        if not evidence:
            return None
        visible = self._visible_evidence(evidence)
        selected = max(
            visible or evidence,
            key=lambda item: (item.processed_at, item.camera_id, item.frame_sequence),
        )
        if visible:
            return selected
        return dataclasses.replace(selected, visible=False, decision_margin=None)

    def _visible_evidence(
        self, evidence: tuple[SlotObservation, ...]
    ) -> tuple[SlotObservation, ...]:
        """Keep tag sightings whose decision margin meets policy."""
        return tuple(
            item
            for item in evidence
            if item.qualified_visible(self.policy.minimum_decision_margin)
        )

    @staticmethod
    def _unassigned_state(slot_id: str) -> SlotState:
        """Represent an intentionally unmonitored slot without reporting a fault."""
        return SlotState(
            slot_id=slot_id,
            state=OccupancyState.UNKNOWN,
            stable_state="UNKNOWN",
            confidence=0.0,
            reason="camera_unassigned",
            changed_at=0.0,
            stable_changed_at=0.0,
            last_observation_at=None,
            observation_age_ms=None,
            source_camera_ids=(),
        )
