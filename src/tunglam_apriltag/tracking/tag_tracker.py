"""Tag tracking state machine with lost-tag timeout.

State transitions::

    SEARCHING
       | valid detection
       v
    TRACKING
       | tag absent longer than lost_timeout_s
       v
    LOST
       | valid detection
       v
    TRACKING
"""

from __future__ import annotations

import logging
import time
from enum import Enum

from tunglam_apriltag.models import TagDetection, TagPose, TrackingResult

LOGGER = logging.getLogger(__name__)


class TrackingState(Enum):
    SEARCHING = "SEARCHING"
    TRACKING = "TRACKING"
    LOST = "LOST"


class TagTracker:
    """Tracks a single tag through time with explicit state transitions.

    Parameters
    ----------
    lost_timeout_s:
        Seconds of no valid detection before transitioning to ``LOST``.
    maximum_pose_jump_m:
        Maximum allowed Euclidean translation jump between consecutive
        frames (metres).  Poses exceeding this are treated as outliers.
    """

    def __init__(
        self,
        lost_timeout_s: float = 0.25,
        maximum_pose_jump_m: float = 0.30,
    ) -> None:
        self._lost_timeout_s = lost_timeout_s
        self._max_jump_m = maximum_pose_jump_m

        self._state: TrackingState = TrackingState.SEARCHING
        self._last_detection: TagDetection | None = None
        self._last_pose: TagPose | None = None
        self._last_seen_s: float = 0.0
        self._age_s: float = 0.0

    def update(
        self,
        detections: list[TagDetection],
        poses: list[TagPose],
        now: float | None = None,
    ) -> TrackingResult:
        """Update tracking state with the latest detections and poses.

        Parameters
        ----------
        detections:
            Validated detections from the current frame.
        poses:
            Corresponding poses (same indices as detections, possibly empty).
        now:
            Current monotonic time.  Defaults to ``time.monotonic()``.

        Returns
        -------
        The current ``TrackingResult``.
        """
        if now is None:
            now = time.monotonic()

        # --- Pick best detection (first valid, by highest decision margin) ---
        best_detection: TagDetection | None = None
        best_pose: TagPose | None = None

        if detections:
            best_detection = max(detections, key=lambda d: d.decision_margin)
            # Find matching pose
            for p in poses:
                if p.tag_id == best_detection.tag_id:
                    best_pose = p
                    break

        # --- State machine ---
        if self._state == TrackingState.SEARCHING:
            if best_detection is not None:
                self._enter_tracking(best_detection, best_pose, now)
            # else stay SEARCHING

        elif self._state == TrackingState.TRACKING:
            if best_detection is not None:
                # Check pose jump outlier
                if best_pose is not None and self._last_pose is not None:
                    jump = _translation_distance(best_pose, self._last_pose)
                    if jump > self._max_jump_m:
                        LOGGER.debug(
                            "Pose jump %.3f m exceeds max %.3f m — outlier",
                            jump,
                            self._max_jump_m,
                        )
                        best_pose = None  # reject outlier pose
                    else:
                        pass  # pose accepted

                self._last_detection = best_detection
                if best_pose is not None:
                    self._last_pose = best_pose
                self._last_seen_s = now
                self._age_s = 0.0
            else:
                # Tag lost — check timeout
                self._age_s = now - self._last_seen_s
                if self._age_s > self._lost_timeout_s:
                    self._enter_lost(now)

        elif self._state == TrackingState.LOST:
            if best_detection is not None:
                self._enter_tracking(best_detection, best_pose, now)
            else:
                self._age_s = now - self._last_seen_s

        # --- Build result ---
        return TrackingResult(
            state=self._state.value,
            detection=self._last_detection,
            pose=self._last_pose,
            age_s=self._age_s,
        )

    # -- Internal transitions ---------------------------------------------------

    def _enter_tracking(self, detection: TagDetection, pose: TagPose | None, now: float) -> None:
        LOGGER.info("State: SEARCHING -> TRACKING (id=%d)", detection.tag_id)
        self._state = TrackingState.TRACKING
        self._last_detection = detection
        self._last_pose = pose
        self._last_seen_s = now
        self._age_s = 0.0

    def _enter_lost(self, now: float) -> None:
        LOGGER.info("State: TRACKING -> LOST (timeout=%.2f s)", self._lost_timeout_s)
        self._state = TrackingState.LOST
        self._last_detection = None
        # Keep last_pose for debug, but it's marked stale by state=LOST
        self._age_s = now - self._last_seen_s

    # -- Properties -------------------------------------------------------------

    @property
    def state(self) -> TrackingState:
        return self._state

    @property
    def last_detection(self) -> TagDetection | None:
        return self._last_detection

    @property
    def last_pose(self) -> TagPose | None:
        return self._last_pose


def _translation_distance(a: TagPose, b: TagPose) -> float:
    """Euclidean distance between two pose translations."""
    return float(np.linalg.norm(a.translation_m - b.translation_m))


import numpy as np  # noqa: E402
