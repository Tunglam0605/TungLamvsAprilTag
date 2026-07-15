"""Pose estimation from AprilTag detections.

Uses OpenCV's ``solvePnP`` to compute the 3D pose of a tag given its
detected corners and the camera intrinsic parameters.
"""

from __future__ import annotations

import logging

import cv2
import numpy as np

from tunglam_apriltag.geometry.calibration import IntrinsicProfile
from tunglam_apriltag.geometry.transforms import (
    is_valid_rotation_matrix,
    rvec_to_rotation_matrix,
)
from tunglam_apriltag.models import TagDetection, TagPose

LOGGER = logging.getLogger(__name__)


def _object_points(tag_size_m: float) -> np.ndarray:
    """Return 3D object points for a square tag in the tag frame (z=0)."""
    s2 = tag_size_m / 2.0
    return np.array(
        [
            [-s2, -s2, 0.0],
            [s2, -s2, 0.0],
            [s2, s2, 0.0],
            [-s2, s2, 0.0],
        ],
        dtype=np.float64,
    )


class PoseEstimator:
    """Estimates 3D tag pose from 2D detections.

    Parameters
    ----------
    calibration:
        Validated intrinsic profile.
    tag_size_m:
        Physical side length of the tag in metres.
    """

    def __init__(self, calibration: IntrinsicProfile, tag_size_m: float) -> None:
        self._calibration = calibration
        self._tag_size_m = tag_size_m
        self._obj_points = _object_points(tag_size_m)

    def estimate(self, detection: TagDetection) -> TagPose | None:
        """Estimate the 3D pose of a detected tag.

        Parameters
        ----------
        detection:
            A validated 2D tag detection.

        Returns
        -------
        A ``TagPose`` if estimation succeeds and the result is valid,
        or ``None`` if the pose is rejected.
        """
        corners = detection.corners_px.astype(np.float64).reshape(4, 2)

        success, rvec, tvec = cv2.solvePnP(
            self._obj_points,
            corners,
            self._calibration.camera_matrix,
            self._calibration.dist_coeffs,
            useExtrinsicGuess=False,
            flags=cv2.SOLVEPNP_ITERATIVE,
        )

        if not success:
            LOGGER.debug("solvePnP failed for tag id=%d", detection.tag_id)
            return None

        r_mat = rvec_to_rotation_matrix(rvec)
        t = tvec.flatten()

        if not _is_pose_valid(r_mat, t):
            LOGGER.debug("Pose validation failed for tag id=%d", detection.tag_id)
            return None

        return TagPose(
            family=detection.family,
            tag_id=detection.tag_id,
            translation_m=t,
            rotation_matrix=r_mat,
            pose_error=None,
            captured_at_s=detection.captured_at_s,
        )

    @property
    def calibration(self) -> IntrinsicProfile:
        return self._calibration

    @property
    def tag_size_m(self) -> float:
        return self._tag_size_m


def _is_pose_valid(r_mat: np.ndarray, t: np.ndarray) -> bool:
    """Validate a pose estimate.

    Rejects poses where the rotation matrix is invalid, translation
    contains NaN/Inf, or the tag is behind the camera (z <= 0).
    """
    if not is_valid_rotation_matrix(r_mat):
        return False
    if not np.all(np.isfinite(t)):
        return False
    if t.shape != (3,):
        return False
    if t[2] <= 0:
        return False
    return True
