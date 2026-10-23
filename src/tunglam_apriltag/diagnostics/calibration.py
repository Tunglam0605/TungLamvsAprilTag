"""geometry/calibration.py — Đọc, kiểm tra và quản lý thông số camera.

Thông số intrinsic của camera (tiêu cự, tâm ảnh, méo ảnh) được lưu trong
file TOML. File này chịu trách nhiệm:
1. Đọc file TOML → IntrinsicProfile
2. Kiểm tra tính hợp lệ (fx>0, không NaN, ...)
3. Tự động tìm profile theo độ phân giải

Về camera intrinsic:
- fx, fy: Tiêu cự theo pixel. fx = F * W / sensor_width (F=tiêu cự mm)
- cx, cy: Tâm ảnh (thường = width/2, height/2)
- k1, k2, k3: Méo hình thùng (radial distortion)
- p1, p2: Méo tiếp tuyến (tangential distortion)

Pose estimation CHỈ hoạt động khi có intrinsic hợp lệ.
Không bao giờ được dùng intrinsic giả.
"""

from __future__ import annotations

# Diagnostics-only module.
import logging
import pathlib
from typing import Any

import numpy as np

from tunglam_apriltag.compat.toml import load as load_toml

LOGGER = logging.getLogger(__name__)


class IntrinsicProfile:
    """IntrinsicProfile — Thông số nội tại của camera cho một độ phân giải.

    Attributes:
        width: Chiều rộng ảnh (pixel)
        height: Chiều cao ảnh (pixel)
        camera_matrix: Ma trận 3×3 [[fx, 0, cx], [0, fy, cy], [0, 0, 1]]
        dist_coeffs: Hệ số méo, shape (1, 5) [k1, k2, p1, p2, k3]
        reprojection_error: Sai số tái chiếu RMS (càng nhỏ càng tốt)

    Dùng trong PoseEstimator để tính pose 3D từ ảnh 2D.
    """

    def __init__(
        self,
        width: int,
        height: int,
        camera_matrix: np.ndarray,
        dist_coeffs: np.ndarray,
        reprojection_error: float | None = None,
    ) -> None:
        """Store and immediately validate one resolution-specific calibration."""
        self.width = width
        self.height = height
        self.camera_matrix = camera_matrix      # Ma trận 3×3
        self.dist_coeffs = dist_coeffs          # Hệ số méo (1, 5)
        self.reprojection_error = reprojection_error  # Sai số (pixel)
        self._validate()  # Tự động kiểm tra ngay khi tạo

    def _validate(self) -> None:
        """Kiểm tra intrinsic hợp lệ. Raise ValueError nếu sai."""
        k = self.camera_matrix
        if k.shape != (3, 3):
            raise ValueError(f"camera_matrix must be (3, 3), got {k.shape}")

        fx, fy = k[0, 0], k[1, 1]  # Tiêu cự
        cx, cy = k[0, 2], k[1, 2]  # Tâm ảnh

        if fx <= 0 or fy <= 0:
            raise ValueError(f"Focal lengths must be positive, got fx={fx}, fy={fy}")
        if cx <= 0 or cy <= 0:
            raise ValueError(f"Principal point must be positive, got cx={cx}, cy={cy}")
        if np.any(~np.isfinite(k)):
            raise ValueError("camera_matrix contains NaN or Inf")
        if np.any(~np.isfinite(self.dist_coeffs)):
            raise ValueError("dist_coeffs contains NaN or Inf")


# ---------------------------------------------------------------------------
# Đọc file calibration
# ---------------------------------------------------------------------------


def load_intrinsic(path: pathlib.Path | str) -> IntrinsicProfile:
    """load_intrinsic — Đọc file TOML chứa intrinsic và trả về IntrinsicProfile.

    Cấu trúc file TOML:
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
    path = pathlib.Path(path).resolve()

    if not path.is_file():
        raise FileNotFoundError(f"Calibration file not found: {path}")

    with open(path, "rb") as fh:
        raw: dict[str, Any] = load_toml(fh)

    profile = raw.get("profile", raw)
    width = int(profile["width"])
    height = int(profile["height"])

    k_raw = profile["camera_matrix"]
    camera_matrix = np.array([
        [k_raw["fx"], 0.0, k_raw["cx"]],
        [0.0, k_raw["fy"], k_raw["cy"]],
        [0.0, 0.0, 1.0],
    ], dtype=np.float64)

    d_raw = profile["dist_coeffs"]
    dist_coeffs = np.array([
        [d_raw["k1"], d_raw["k2"], d_raw["p1"], d_raw["p2"], d_raw.get("k3", 0.0)]
    ], dtype=np.float64)

    reprojection_error = profile.get("reprojection_error")

    return IntrinsicProfile(width, height, camera_matrix, dist_coeffs, reprojection_error)


# ---------------------------------------------------------------------------
# Tự động tìm profile theo độ phân giải
# ---------------------------------------------------------------------------


def profile_for_resolution(
    width: int,
    height: int,
    calib_dir: pathlib.Path | str | None = None,
) -> IntrinsicProfile | None:
    """profile_for_resolution — Tìm file calibration theo độ phân giải.

    Quét thư mục calibration/ tìm file TOML có width×height khớp.
    Trả về profile đầu tiên tìm thấy, hoặc None nếu không có.

    Parameters
    ----------
    width, height: Độ phân giải cần tìm
    calib_dir: Thư mục chứa file calibration (mặc định: calibration/)

    Returns
    -------
    IntrinsicProfile | None
    """
    calib_path = _resolve_calib_dir(calib_dir)

    if not calib_path.is_dir():
        LOGGER.warning("Calibration directory not found: %s", calib_path)
        return None

    for fpath in sorted(calib_path.glob("*.toml")):
        try:
            profile = load_intrinsic(fpath)
        except Exception:
            LOGGER.debug("Skipping invalid calibration file: %s", fpath)
            continue

        if profile.width == width and profile.height == height:
            LOGGER.info("Found calibration profile for %dx%d: %s", width, height, fpath.name)
            return profile

    return None


# ---------------------------------------------------------------------------
# Kiểm tra calibration hợp lệ
# ---------------------------------------------------------------------------


def is_calibration_valid(profile: IntrinsicProfile | None, strict: bool = False) -> bool:
    """is_calibration_valid — Kiểm tra xem profile có dùng được cho pose không.

    Parameters
    ----------
    profile: IntrinsicProfile hoặc None
    strict: Nếu True, yêu cầu reprojection_error != None và < 1.0

    Returns
    -------
    bool — True = hợp lệ, có thể dùng cho pose estimation
    """
    if profile is None:
        return False
    if not np.isfinite(profile.camera_matrix).all():
        return False
    fx, fy = profile.camera_matrix[0, 0], profile.camera_matrix[1, 1]
    if fx <= 0 or fy <= 0:
        return False
    if strict and (profile.reprojection_error is None or profile.reprojection_error > 1.0):
        return False
    return True


# ---------------------------------------------------------------------------
# Hàm nội bộ
# ---------------------------------------------------------------------------


def _resolve_calib_dir(path: pathlib.Path | str | None) -> pathlib.Path:
    """Xác định thư mục calibration — mặc định là calibration/ ở thư mục gốc dự án."""
    if path is not None:
        return pathlib.Path(path).resolve()
    return pathlib.Path(__file__).resolve().parent.parent.parent.parent / "calibration"

