"""geometry/pose_estimator.py — Tính vị trí 3D của tag trong không gian.

Đây là module "xịn" nhất — từ 4 góc 2D của tag trong ảnh, nó tính ra
vị trí (x, y, z) và góc xoay (roll, pitch, yaw) của tag trong không gian 3D.

Thuật toán: solvePnP (Perspective-n-Point)
- Đầu vào:
  + 4 điểm 3D: object points — toạ độ 4 góc tag trong "tag frame" (z=0)
    [(-s/2, -s/2, 0), (s/2, -s/2, 0), (s/2, s/2, 0), (-s/2, s/2, 0)]
  + 4 điểm 2D: image points — 4 góc tag trong ảnh (từ detection)
  + Camera matrix: [fx, 0, cx; 0, fy, cy; 0, 0, 1]
  + Distortion coeffs: [k1, k2, p1, p2, k3]
- Đầu ra:
  + rvec (rotation vector) — góc xoay của tag so với camera (3,)
  + tvec (translation vector) — vị trí của tag so với camera (3,)

Công thức toán:
    pixel_2D = K × [R | t] × point_3D
    solvePnP tìm R và t sao cho công thức trên đúng với 4 cặp điểm.

Chi tiết:
- K (camera matrix): chứa tiêu cự và tâm ảnh — từ calibration
- [R | t] (extrinsic matrix): R = xoay, t = tịnh tiến — ĐÂY LÀ KẾT QUẢ
- point_3D: toạ độ trong tag frame (biết trước)
- pixel_2D: toạ độ trong ảnh (từ detection)
"""

from __future__ import annotations

# Diagnostics-only module.
import logging

import cv2  # cv2.solvePnP — thuật toán chính
import numpy as np

from tunglam_apriltag.diagnostics.calibration import IntrinsicProfile
from tunglam_apriltag.diagnostics.transforms import (
    is_valid_rotation_matrix,
    rvec_to_rotation_matrix,
)
from tunglam_apriltag.models import TagDetection, TagPose

LOGGER = logging.getLogger(__name__)


def _object_points(tag_size_m: float) -> np.ndarray:
    """Tạo 4 điểm 3D của tag trong "tag frame" (z=0).

    Tag frame: gốc tại tâm tag, trục Z hướng ra ngoài.
    4 góc tag nằm trên mặt phẳng z=0.

    Thứ tự: dưới-trái, dưới-phải, trên-phải, trên-trái
    (phải KHỚP với thứ tự corners từ AprilTag detection)

    Parameters
    ----------
    tag_size_m: float — Kích thước tag (mét)

    Returns
    -------
    np.ndarray shape (4, 3)
    """
    s2 = tag_size_m / 2.0
    return np.array([
        [-s2, -s2, 0.0],   # Góc 0: dưới-trái
        [ s2, -s2, 0.0],   # Góc 1: dưới-phải
        [ s2,  s2, 0.0],   # Góc 2: trên-phải
        [-s2,  s2, 0.0],   # Góc 3: trên-trái
    ], dtype=np.float64)


class PoseEstimator:
    """PoseEstimator — Tính vị trí 3D của tag.

    Parameters
    ----------
    calibration: IntrinsicProfile
        Thông số camera (fx, fy, cx, cy, distortion)
    tag_size_m: float
        Kích thước cạnh tag (mét) — PHẢI đo thực tế
    """

    def __init__(self, calibration: IntrinsicProfile, tag_size_m: float) -> None:
        """Precompute tag object points for repeated solvePnP estimates."""
        self._calibration = calibration
        self._tag_size_m = tag_size_m
        self._obj_points = _object_points(tag_size_m)  # Tính 1 lần, dùng lại

    def estimate(self, detection: TagDetection) -> TagPose | None:
        """estimate() — Tính pose 3D của một tag từ detection 2D.

        Parameters
        ----------
        detection: TagDetection
            Kết quả detection (4 góc trong ảnh)

        Returns
        -------
        TagPose | None
            TagPose chứa (x, y, z, roll, pitch, yaw) nếu thành công
            None nếu solvePnP thất bại hoặc pose không hợp lệ

        Quy trình:
        1. Lấy 4 góc tag từ detection (image points)
        2. Gọi solvePnP với object points + image points + camera matrix
        3. Chuyển rvec (vector) → rotation matrix (ma trận)
        4. Kiểm tra pose hợp lệ (z>0, rotation valid, không NaN)
        5. Trả về TagPose
        """
        # Bước 1: Lấy 4 góc tag (image points) — shape (4, 2)
        corners = detection.corners_px.astype(np.float64).reshape(4, 2)

        # Bước 2: solvePnP — thuật toán chính
        # Đầu vào: object points (biết trước), image points (từ detection),
        #          camera matrix + distortion (từ calibration)
        # Đầu ra: rvec (xoay), tvec (tịnh tiến)
        success, rvec, tvec = cv2.solvePnP(
            self._obj_points,      # 4 điểm 3D trong tag frame
            corners,               # 4 điểm 2D trong ảnh
            self._calibration.camera_matrix,  # Ma trận intrinsic
            self._calibration.dist_coeffs,    # Hệ số méo
            useExtrinsicGuess=False,          # Không dùng pose từ frame trước
            flags=cv2.SOLVEPNP_ITERATIVE,     # Phương pháp iterative (chính xác nhất)
        )

        if not success:
            LOGGER.debug("solvePnP failed for tag id=%d", detection.tag_id)
            return None

        # Bước 3: Chuyển rvec (Rodrigues vector) → rotation matrix 3×3
        r_mat = rvec_to_rotation_matrix(rvec)
        t = tvec.flatten()  # shape (3,)

        # Bước 4: Kiểm tra pose hợp lệ
        if not _is_pose_valid(r_mat, t):
            LOGGER.debug("Pose validation failed for tag id=%d", detection.tag_id)
            return None

        # Bước 5: Trả về TagPose
        return TagPose(
            family=detection.family,
            tag_id=detection.tag_id,
            translation_m=t,                    # [x, y, z] mét
            rotation_matrix=r_mat,              # Ma trận xoay 3×3
            pose_error=None,                    # solvePnP không trả error trực tiếp
            captured_at_s=detection.captured_at_s,
        )

    @property
    def calibration(self) -> IntrinsicProfile:
        """Return the intrinsic profile used for pose estimation."""
        return self._calibration

    @property
    def tag_size_m(self) -> float:
        """Return the configured physical AprilTag edge length in metres."""
        return self._tag_size_m


def _is_pose_valid(r_mat: np.ndarray, t: np.ndarray) -> bool:
    """_is_pose_valid — Kiểm tra pose có hợp lý không.

    Loại bỏ:
    - Rotation matrix không hợp lệ (không phải SO(3))
    - Translation chứa NaN hoặc Inf
    - Translation không đúng shape
    - Tag ở SAU camera (z <= 0) — vật thật không thể ở sau camera
    """
    if not is_valid_rotation_matrix(r_mat):
        return False
    if not np.all(np.isfinite(t)):
        return False
    if t.shape != (3,):
        return False
    if t[2] <= 0:  # Tag phải ở trước camera
        return False
    return True

