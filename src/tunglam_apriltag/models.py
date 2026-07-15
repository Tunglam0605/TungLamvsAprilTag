"""Immutable data contracts for the AprilTag pipeline.

All domain data MUST use these contracts rather than raw dicts or tuples.
"""

from __future__ import annotations

import dataclasses

import numpy as np


@dataclasses.dataclass(frozen=True)
class FramePacket:
    """A captured camera frame with monotonic timestamp and sequence number.

    Attributes:
        frame_bgr: Image in BGR format, shape (H, W, 3).
        captured_at_s: Monotonic timestamp from time.monotonic().
        sequence: Monotonic frame sequence number.
    """

    frame_bgr: np.ndarray
    captured_at_s: float
    sequence: int


@dataclasses.dataclass(frozen=True)
class TagDetection:
    """A single AprilTag detection result.

    Attributes:
        family: Tag family string, e.g. 'tag36h11'.
        tag_id: Decoded tag ID.
        corners_px: Four corner pixel coordinates, shape (4, 2).
            Order: bottom-left, bottom-right, top-right, top-left.
        center_px: Tag center in pixel coordinates, shape (2,).
        hamming: Hamming distance to the nearest code word.
        decision_margin: Detection quality metric (larger is better).
        captured_at_s: Monotonic timestamp matching the source frame.
    """

    family: str
    tag_id: int
    corners_px: np.ndarray  # shape (4, 2)
    center_px: np.ndarray  # shape (2,)
    hamming: int
    decision_margin: float
    captured_at_s: float


@dataclasses.dataclass(frozen=True)
class TagPose:
    """Estimated 3D pose of an AprilTag relative to the camera.

    Transformation convention:
        p_camera = R @ p_tag + t

    Attributes:
        family: Tag family string.
        tag_id: Decoded tag ID.
        translation_m: Translation vector [x, y, z] in metres, shape (3,).
        rotation_matrix: Rotation matrix from tag frame to camera frame,
            shape (3, 3).
        pose_error: Optional reprojection error metric.
        captured_at_s: Monotonic timestamp matching the source frame.
    """

    family: str
    tag_id: int
    translation_m: np.ndarray  # shape (3,)
    rotation_matrix: np.ndarray  # shape (3, 3)
    pose_error: float | None
    captured_at_s: float


@dataclasses.dataclass(frozen=True)
class TrackingResult:
    """Output of the tracking/filtering stage.

    Attributes:
        state: Current tracking state.
        detection: The most recent valid detection, or None if lost.
        pose: The most recent valid pose, or None if lost or not calibrated.
        age_s: Time in seconds since the tag was last reliably detected.
    """

    state: str  # 'SEARCHING' | 'TRACKING' | 'LOST'
    detection: TagDetection | None
    pose: TagPose | None
    age_s: float
