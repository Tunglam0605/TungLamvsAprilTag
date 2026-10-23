"""Tests for Phase 2 — Camera Calibration Support.

All tests use synthetic or fixture files.  No real camera required.
"""

from __future__ import annotations

import pathlib

import numpy as np
import pytest

from tunglam_apriltag.diagnostics.calibration import (
    IntrinsicProfile,
    is_calibration_valid,
    load_intrinsic,
    profile_for_resolution,
)

# ---------------------------------------------------------------------------
# IntrinsicProfile validation
# ---------------------------------------------------------------------------


class TestIntrinsicProfile:
    def test_valid_profile(self) -> None:
        k = np.array([[600.0, 0.0, 320.0], [0.0, 600.0, 240.0], [0.0, 0.0, 1.0]])
        d = np.zeros((1, 5))
        profile = IntrinsicProfile(640, 480, k, d, reprojection_error=0.35)
        assert profile.width == 640
        assert profile.reprojection_error == 0.35

    def test_invalid_focal_length_raises(self) -> None:
        k = np.array([[0.0, 0.0, 320.0], [0.0, 600.0, 240.0], [0.0, 0.0, 1.0]])
        d = np.zeros((1, 5))
        with pytest.raises(ValueError, match="Focal lengths must be positive"):
            IntrinsicProfile(640, 480, k, d)

    def test_invalid_principal_point_raises(self) -> None:
        k = np.array([[600.0, 0.0, 0.0], [0.0, 600.0, 240.0], [0.0, 0.0, 1.0]])
        d = np.zeros((1, 5))
        with pytest.raises(ValueError, match="Principal point must be positive"):
            IntrinsicProfile(640, 480, k, d)

    def test_nan_matrix_raises(self) -> None:
        k = np.array([[np.nan, 0.0, 320.0], [0.0, 600.0, 240.0], [0.0, 0.0, 1.0]])
        d = np.zeros((1, 5))
        with pytest.raises(ValueError, match="camera_matrix contains NaN or Inf"):
            IntrinsicProfile(640, 480, k, d)

    def test_wrong_matrix_shape_raises(self) -> None:
        k = np.eye(4)
        d = np.zeros((1, 5))
        with pytest.raises(ValueError, match="camera_matrix must be"):
            IntrinsicProfile(640, 480, k, d)


# ---------------------------------------------------------------------------
# is_calibration_valid
# ---------------------------------------------------------------------------


class TestIsCalibrationValid:
    def test_none_profile_is_invalid(self) -> None:
        assert is_calibration_valid(None) is False

    def test_valid_profile_returns_true(self) -> None:
        k = np.array([[600.0, 0.0, 320.0], [0.0, 600.0, 240.0], [0.0, 0.0, 1.0]])
        d = np.zeros((1, 5))
        profile = IntrinsicProfile(640, 480, k, d)
        assert is_calibration_valid(profile) is True

    def test_strict_rejects_low_reprojection_error(self) -> None:
        k = np.array([[600.0, 0.0, 320.0], [0.0, 600.0, 240.0], [0.0, 0.0, 1.0]])
        d = np.zeros((1, 5))
        profile = IntrinsicProfile(640, 480, k, d, reprojection_error=None)
        assert is_calibration_valid(profile, strict=True) is False


# ---------------------------------------------------------------------------
# load_intrinsic
# ---------------------------------------------------------------------------


class TestLoadIntrinsic:
    def test_missing_file_raises(self) -> None:
        with pytest.raises(FileNotFoundError):
            load_intrinsic("/nonexistent/profile.toml")

    def test_load_valid_file(self, tmp_path: pathlib.Path) -> None:
        toml_content = """
[profile]
width = 640
height = 480
reprojection_error = 0.35

[profile.camera_matrix]
fx = 615.0
fy = 615.0
cx = 320.0
cy = 240.0

[profile.dist_coeffs]
k1 = -0.28
k2 = 0.07
p1 = 0.001
p2 = -0.002
k3 = 0.0
"""
        fpath = tmp_path / "calib.toml"
        fpath.write_text(toml_content)
        profile = load_intrinsic(fpath)
        assert profile.width == 640
        assert profile.height == 480
        assert profile.camera_matrix[0, 0] == 615.0
        assert profile.reprojection_error == 0.35


# ---------------------------------------------------------------------------
# profile_for_resolution (integration test using tmp files)
# ---------------------------------------------------------------------------


class TestProfileForResolution:
    def test_empty_directory_returns_none(self, tmp_path: pathlib.Path) -> None:
        result = profile_for_resolution(640, 480, calib_dir=tmp_path)
        assert result is None

    def test_nonexistent_directory_returns_none(self) -> None:
        result = profile_for_resolution(640, 480, calib_dir="/nonexistent/calib")
        assert result is None

    def test_matching_resolution_found(self, tmp_path: pathlib.Path) -> None:
        toml_content = """
[profile]
width = 640
height = 480

[profile.camera_matrix]
fx = 600.0
fy = 600.0
cx = 320.0
cy = 240.0

[profile.dist_coeffs]
k1 = 0.0
k2 = 0.0
p1 = 0.0
p2 = 0.0
k3 = 0.0
"""
        (tmp_path / "calib_640x480.toml").write_text(toml_content)

        result = profile_for_resolution(640, 480, calib_dir=tmp_path)
        assert result is not None
        assert result.width == 640

    def test_non_matching_resolution_returns_none(self, tmp_path: pathlib.Path) -> None:
        toml_content = """
[profile]
width = 1280
height = 720

[profile.camera_matrix]
fx = 1200.0
fy = 1200.0
cx = 640.0
cy = 360.0

[profile.dist_coeffs]
k1 = 0.0
k2 = 0.0
p1 = 0.0
p2 = 0.0
k3 = 0.0
"""
        (tmp_path / "calib_hd.toml").write_text(toml_content)

        result = profile_for_resolution(640, 480, calib_dir=tmp_path)
        assert result is None
