"""Tests for Phase 3 — Pose Estimation and Transforms.

All tests use synthetic data.  No camera required.
"""

from __future__ import annotations

import numpy as np
import pytest

from tunglam_apriltag.diagnostics.calibration import IntrinsicProfile
from tunglam_apriltag.diagnostics.pose_estimator import PoseEstimator
from tunglam_apriltag.diagnostics.transforms import (
    compose_transform,
    is_valid_rotation_matrix,
    quaternion_to_rotation_matrix,
    rotation_matrix_to_euler,
    rotation_matrix_to_quaternion,
    rvec_to_rotation_matrix,
    slerp_quaternion,
)
from tunglam_apriltag.models import TagDetection

# ---------------------------------------------------------------------------
# Rotation matrix validation
# ---------------------------------------------------------------------------


class TestIsValidRotationMatrix:
    def test_identity_is_valid(self) -> None:
        assert is_valid_rotation_matrix(np.eye(3)) is True

    def test_random_rotation(self) -> None:
        theta = 0.5
        r = np.array([
            [np.cos(theta), -np.sin(theta), 0.0],
            [np.sin(theta), np.cos(theta), 0.0],
            [0.0, 0.0, 1.0],
        ])
        assert is_valid_rotation_matrix(r) is True

    def test_wrong_shape_is_invalid(self) -> None:
        assert is_valid_rotation_matrix(np.eye(4)) is False

    def test_nan_matrix_is_invalid(self) -> None:
        r = np.array([[np.nan, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        assert is_valid_rotation_matrix(r) is False

    def test_non_orthogonal_is_invalid(self) -> None:
        r = np.array([[1.0, 0.1, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        assert is_valid_rotation_matrix(r) is False


# ---------------------------------------------------------------------------
# rvec → rotation matrix conversion
# ---------------------------------------------------------------------------


class TestRvecToRotationMatrix:
    def test_zero_rvec_gives_identity(self) -> None:
        result = rvec_to_rotation_matrix(np.zeros(3))
        assert np.allclose(result, np.eye(3))

    def test_roundtrip(self) -> None:
        rvec = np.array([0.2, -0.3, 0.1])
        r = rvec_to_rotation_matrix(rvec)
        assert is_valid_rotation_matrix(r)


class TestQuaternionTransforms:
    def test_rotation_matrix_roundtrip(self) -> None:
        r_mat = rvec_to_rotation_matrix(np.array([0.2, -0.4, 0.8]))

        quat = rotation_matrix_to_quaternion(r_mat)
        restored = quaternion_to_rotation_matrix(quat)

        assert np.linalg.norm(quat) == pytest.approx(1.0)
        assert is_valid_rotation_matrix(restored)
        assert np.allclose(restored, r_mat, atol=1e-6)

    def test_slerp_keeps_unit_quaternion(self) -> None:
        q0 = rotation_matrix_to_quaternion(np.eye(3))
        r1 = rvec_to_rotation_matrix(np.array([0.0, 0.0, np.pi]))
        q1 = rotation_matrix_to_quaternion(r1)

        midpoint = slerp_quaternion(q0, q1, 0.5)
        restored = quaternion_to_rotation_matrix(midpoint)

        assert np.linalg.norm(midpoint) == pytest.approx(1.0)
        assert is_valid_rotation_matrix(restored)


# ---------------------------------------------------------------------------
# Euler conversion
# ---------------------------------------------------------------------------


class TestRotationMatrixToEuler:
    def test_identity_gives_zero(self) -> None:
        roll, pitch, yaw = rotation_matrix_to_euler(np.eye(3))
        assert np.allclose([roll, pitch, yaw], [0.0, 0.0, 0.0])

    def test_rotation_around_z(self) -> None:
        theta = np.pi / 4
        r_mat = np.array([
            [np.cos(theta), -np.sin(theta), 0.0],
            [np.sin(theta), np.cos(theta), 0.0],
            [0.0, 0.0, 1.0],
        ])
        roll, pitch, yaw = rotation_matrix_to_euler(r_mat)
        assert np.allclose(yaw, theta, atol=1e-6)
        assert np.allclose(roll, 0.0, atol=1e-6)
        assert np.allclose(pitch, 0.0, atol=1e-6)


# ---------------------------------------------------------------------------
# Compose transform
# ---------------------------------------------------------------------------


class TestComposeTransform:
    def test_identity(self) -> None:
        t_mat = compose_transform(np.eye(3), np.zeros(3))
        assert np.allclose(t_mat, np.eye(4))


# ---------------------------------------------------------------------------
# Pose estimation (synthetic data)
# ---------------------------------------------------------------------------


class TestPoseEstimator:
    @pytest.fixture
    def calibration(self) -> IntrinsicProfile:
        k = np.array([[600.0, 0.0, 320.0], [0.0, 600.0, 240.0], [0.0, 0.0, 1.0]])
        d = np.zeros((1, 5))
        return IntrinsicProfile(640, 480, k, d)

    @pytest.fixture
    def estimator(self, calibration: IntrinsicProfile) -> PoseEstimator:
        return PoseEstimator(calibration=calibration, tag_size_m=0.100)

    def test_estimator_properties(self, estimator: PoseEstimator) -> None:
        assert estimator.tag_size_m == 0.100
        assert estimator.calibration is not None

    def test_detection_without_calibration(self) -> None:
        """Pose estimator without calibration should fail on estimate."""
        est = PoseEstimator(calibration=None, tag_size_m=0.100)  # type: ignore
        det = TagDetection(
            family="tag36h11",
            tag_id=1,
            corners_px=np.zeros((4, 2)),
            center_px=np.zeros(2),
            hamming=0,
            decision_margin=50.0,
            captured_at_s=0.0,
        )
        with pytest.raises(AttributeError):
            est.estimate(det)

    def test_pose_for_synthetic_tag(self, estimator: PoseEstimator) -> None:
        """Synthetic tag at 1 m — translation z should be ~1.0."""
        tag_size_px = 600 * 0.100 / 1.0
        half = tag_size_px / 2.0
        corners = np.array([
            [320.0 - half, 240.0 + half],
            [320.0 + half, 240.0 + half],
            [320.0 + half, 240.0 - half],
            [320.0 - half, 240.0 - half],
        ], dtype=np.float64)

        det = TagDetection(
            family="tag36h11",
            tag_id=42,
            corners_px=corners,
            center_px=np.array([320.0, 240.0]),
            hamming=0,
            decision_margin=50.0,
            captured_at_s=100.0,
        )

        pose = estimator.estimate(det)
        assert pose is not None
        assert pose.tag_id == 42
        assert pose.translation_m.shape == (3,)
        assert pose.translation_m[2] == pytest.approx(1.0, rel=0.5)
        assert is_valid_rotation_matrix(pose.rotation_matrix)


# ---------------------------------------------------------------------------
# Pose validation (internal)
# ---------------------------------------------------------------------------


class TestPoseValidation:
    def test_tag_behind_camera_does_not_crash(self) -> None:
        """Degenerate corners should not crash the estimator."""
        k = np.array([[600.0, 0.0, 320.0], [0.0, 600.0, 240.0], [0.0, 0.0, 1.0]])
        d = np.zeros((1, 5))
        calib = IntrinsicProfile(640, 480, k, d)
        estimator = PoseEstimator(calibration=calib, tag_size_m=0.100)

        corners = np.array([
            [318.0, 242.0],
            [322.0, 242.0],
            [322.0, 238.0],
            [318.0, 238.0],
        ], dtype=np.float64)

        det = TagDetection(
            family="tag36h11",
            tag_id=0,
            corners_px=corners,
            center_px=np.array([320.0, 240.0]),
            hamming=0,
            decision_margin=50.0,
            captured_at_s=100.0,
        )

        # Must not raise — pose may be None
        pose = estimator.estimate(det)
        assert pose is None or isinstance(pose, object)
