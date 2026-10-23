"""Safety-first occupancy state machine for one independently observed slot."""

from __future__ import annotations

import dataclasses
from collections import deque
from enum import Enum

from tunglam_apriltag.warehouse.observations import SlotObservation


class OccupancyState(str, Enum):
    """Internal states used while confirming a stable slot result."""
    UNKNOWN = "UNKNOWN"
    EMPTY_CANDIDATE = "EMPTY_CANDIDATE"
    EMPTY = "EMPTY"
    OCCUPIED_CANDIDATE = "OCCUPIED_CANDIDATE"
    OCCUPIED = "OCCUPIED"
    FAULT = "FAULT"


@dataclasses.dataclass(frozen=True)
class OccupancyPolicy:
    """Thresholds controlling EMPTY/OCCUPIED confirmation and recovery."""
    empty_confirm_frames: int = 3
    occupied_confirm_s: float = 2.0
    empty_confirm_s: float = 2.0
    visible_window_frames: int = 5
    minimum_visible_votes: int = 3
    recovery_confirm_frames: int = 2
    minimum_decision_margin: float = 35.0
    camera_evidence_max_age_s: float = 1.5


@dataclasses.dataclass(frozen=True)
class SlotState:
    """Immutable snapshot exposed by a slot occupancy state machine."""
    slot_id: str
    state: OccupancyState
    stable_state: str
    confidence: float
    reason: str
    changed_at: float
    stable_changed_at: float
    last_observation_at: float | None
    observation_age_ms: float | None
    source_camera_ids: tuple[str, ...]


class SlotOccupancyFsm:
    """Apply complete healthy-camera cycles, never inferring occupied on failure."""

    def __init__(
        self,
        slot_id: str,
        policy: OccupancyPolicy,
        initial_state: str | None = None,
    ) -> None:
        """Create a slot FSM, optionally seeded with a known confirmed state."""
        self.slot_id = slot_id
        self.policy = policy
        self._state = OccupancyState.UNKNOWN
        self._changed_at = 0.0
        self._stable_state = "UNKNOWN"
        self._stable_changed_at = 0.0
        self._last_observation_at: float | None = None
        self._visible_votes: deque[bool] = deque(maxlen=policy.visible_window_frames)
        self._empty_frames = 0
        self._missing_since: float | None = None
        self._visible_since: float | None = None
        self._recovering_after_fault = False
        self._recovering_from_occupied = False
        self._has_confirmed_occupancy = False
        self._was_occupied_before_fault = False
        if initial_state:
            self.seed_confirmed_state(initial_state)

    def seed_confirmed_state(self, state: str, now: float = 0.0) -> None:
        """Seed the FSM with a previously confirmed state from storage or history."""
        normalized = str(state).strip().upper()
        if normalized == "OCCUPIED":
            self._state = OccupancyState.OCCUPIED
            self._stable_state = "OCCUPIED"
            self._has_confirmed_occupancy = True
            self._was_occupied_before_fault = False
            self._recovering_after_fault = False
            self._changed_at = now
            self._stable_changed_at = now
        elif normalized == "EMPTY":
            self._state = OccupancyState.EMPTY
            self._stable_state = "EMPTY"
            self._has_confirmed_occupancy = True
            self._was_occupied_before_fault = False
            self._recovering_after_fault = False
            self._empty_frames = self.policy.empty_confirm_frames
            self._changed_at = now
            self._stable_changed_at = now

    def apply(
        self,
        observations: tuple[SlotObservation, ...],
        *,
        healthy_camera_ids: tuple[str, ...],
        now: float,
    ) -> SlotState:
        """Consume one complete observation cycle and return its snapshot.

        A visible tag is positive evidence of an empty slot. A missing tag can
        become occupied only while at least one assigned camera remains healthy.
        """
        if not healthy_camera_ids:
            self._visible_votes.clear()
            self._empty_frames = 0
            self._missing_since = None
            self._visible_since = None
            if (
                self._state is OccupancyState.OCCUPIED
                or self._stable_state == "OCCUPIED"
                or self._was_occupied_before_fault
            ):
                self._was_occupied_before_fault = True
            self._recovering_after_fault = True
            self._recovering_from_occupied = False
            self._transition(OccupancyState.FAULT, now)
            return self.snapshot("all_cameras_unhealthy", now, ())
        visible = [
            item
            for item in observations
            if item.qualified_visible(self.policy.minimum_decision_margin)
        ]
        if observations:
            self._last_observation_at = max(item.processed_at for item in observations)
        if visible:
            if self._state is OccupancyState.OCCUPIED:
                # A recovered tag must be seen consistently before we clear a
                # confirmed occupied slot.  Keep its stable state occupied
                # while this candidate is collecting evidence.
                self._visible_votes.clear()
                self._empty_frames = 0
                self._recovering_from_occupied = True
                self._visible_since = now
            elif self._recovering_from_occupied:
                self._visible_since = self._visible_since or now
            self._visible_votes.append(True)
            self._missing_since = None
            if (
                self._state is OccupancyState.OCCUPIED_CANDIDATE
                and not self._recovering_from_occupied
                and not self._was_occupied_before_fault
            ):
                self._empty_frames = self.policy.empty_confirm_frames
                self._transition(OccupancyState.EMPTY, now)
                self._has_confirmed_occupancy = True
                return self.snapshot("tag_visible_confirmed", now, healthy_camera_ids)
            self._empty_frames += 1
            if self._recovering_after_fault or self._was_occupied_before_fault:
                required = self.policy.recovery_confirm_frames
            elif self._recovering_from_occupied:
                required = max(
                    self.policy.empty_confirm_frames,
                    self.policy.recovery_confirm_frames,
                )
            else:
                required = self.policy.empty_confirm_frames
            required_votes = min(
                required,
                self.policy.minimum_visible_votes,
                len(self._visible_votes),
            )
            has_time = (
                not self._recovering_from_occupied
                or self.policy.empty_confirm_s <= 0
                or (now - (self._visible_since or now)) >= self.policy.empty_confirm_s
            )
            if (
                self._empty_frames >= required
                and sum(self._visible_votes) >= required_votes
                and has_time
            ):
                self._transition(OccupancyState.EMPTY, now)
                self._has_confirmed_occupancy = True
                recovered_from_occupied = (
                    self._recovering_from_occupied or self._was_occupied_before_fault
                )
                self._recovering_after_fault = False
                self._recovering_from_occupied = False
                self._was_occupied_before_fault = False
                self._visible_since = None
                return self.snapshot(
                    "tag_visible_recovery" if recovered_from_occupied else "tag_visible_confirmed",
                    now,
                    healthy_camera_ids,
                )
            self._transition(OccupancyState.EMPTY_CANDIDATE, now)
            return self.snapshot(
                "tag_visible_recovery"
                if (self._recovering_from_occupied or self._was_occupied_before_fault)
                else "startup_unconfirmed",
                now,
                healthy_camera_ids,
            )
        self._visible_votes.append(False)
        self._empty_frames = 0
        self._visible_since = None
        if self._state is OccupancyState.FAULT:
            if self._was_occupied_before_fault or self._has_confirmed_occupancy:
                self._missing_since = now
                self._transition(OccupancyState.OCCUPIED_CANDIDATE, now)
                return self.snapshot("recovering_after_fault", now, healthy_camera_ids)
            self._transition(OccupancyState.UNKNOWN, now)
            return self.snapshot("recovering_after_fault", now, healthy_camera_ids)
        if self._state is OccupancyState.OCCUPIED:
            self._has_confirmed_occupancy = True
            return self.snapshot("tag_missing_confirmed", now, healthy_camera_ids)
        if self._recovering_from_occupied:
            self._recovering_from_occupied = False
            self._has_confirmed_occupancy = True
            self._transition(OccupancyState.OCCUPIED, now)
            return self.snapshot("tag_missing_confirmed", now, healthy_camera_ids)
        if (
            self._state not in {OccupancyState.EMPTY, OccupancyState.OCCUPIED_CANDIDATE}
            and not (self._has_confirmed_occupancy or self._was_occupied_before_fault)
        ):
            self._transition(OccupancyState.UNKNOWN, now)
            return self.snapshot("insufficient_observations", now, healthy_camera_ids)
        self._missing_since = self._missing_since or now
        if now - self._missing_since >= self.policy.occupied_confirm_s:
            self._transition(OccupancyState.OCCUPIED, now)
            self._has_confirmed_occupancy = True
            self._was_occupied_before_fault = False
            self._recovering_after_fault = False
            return self.snapshot("tag_missing_confirmed", now, healthy_camera_ids)
        self._transition(OccupancyState.OCCUPIED_CANDIDATE, now)
        return self.snapshot("insufficient_observations", now, healthy_camera_ids)

    def snapshot(self, reason: str, now: float, source_camera_ids: tuple[str, ...]) -> SlotState:
        """Return the public state while hiding unconfirmed candidate states."""
        stable = (
            self._state.value
            if self._state
            in {
                OccupancyState.UNKNOWN,
                OccupancyState.EMPTY,
                OccupancyState.OCCUPIED,
                OccupancyState.FAULT,
            }
            else (
                "OCCUPIED"
                if self._recovering_from_occupied
                else (
                    "EMPTY"
                    if (
                        self._state is OccupancyState.OCCUPIED_CANDIDATE
                        and not self._recovering_after_fault
                    )
                    else "UNKNOWN"
                )
            )
        )
        age_ms = (
            None
            if self._last_observation_at is None
            else max(0.0, now - self._last_observation_at) * 1000
        )
        confidence = min(1.0, sum(self._visible_votes) / max(1, self.policy.minimum_visible_votes))
        if stable in {"OCCUPIED", "FAULT"}:
            confidence = 1.0
        if stable != self._stable_state:
            self._stable_state = stable
            self._stable_changed_at = now
        return SlotState(
            self.slot_id,
            self._state,
            stable,
            confidence,
            reason,
            self._changed_at,
            self._stable_changed_at,
            self._last_observation_at,
            age_ms,
            source_camera_ids,
        )

    def _transition(self, state: OccupancyState, now: float) -> None:
        """Change internal state and retain the transition timestamp."""
        if self._state is not state:
            self._state = state
            self._changed_at = now

