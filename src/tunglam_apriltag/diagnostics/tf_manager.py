"""tracking/tf_manager.py — Quản lý transform giữa world, tag và camera.

Khái niệm "TF" (Transform):
- Mỗi vật thể trong không gian 3D có một "hệ toạ độ" riêng (frame).
- TF = phép biến đổi giữa các frame với nhau.
- Biểu diễn bằng ma trận homogeneous 4×4: [[R, t], [0, 0, 0, 1]]

File này quản lý 3 frame chính:
1. World frame: Hệ toạ độ cố định của thế giới thực (phòng, bàn, ...)
2. Tag frame: Hệ toạ độ gắn trên tag (tâm tag, z hướng ra ngoài)
3. Camera frame: Hệ toạ độ gắn trên camera (z hướng về phía trước)

Công thức biến đổi:
    p_world = T_world_tag @ p_tag
    p_camera = T_camera_tag @ p_tag
    → p_world = T_world_tag @ inv(T_camera_tag) @ p_camera
    → T_world_camera = T_world_tag @ inv(T_camera_tag)

Ứng dụng thực tế:
- Bạn dán tag lên tường, biết toạ độ của tag trong phòng (T_world_tag).
- Robot thấy tag (T_camera_tag).
- Tính được robot đang ở đâu trong phòng (T_world_camera).
"""

from __future__ import annotations

# Diagnostics-only module.
import logging

import numpy as np

from tunglam_apriltag.diagnostics.transforms import compose_transform
from tunglam_apriltag.models import TagPose

LOGGER = logging.getLogger(__name__)


class TfManager:
    """TfManager — Quản lý world-frame transform cho mỗi tag ID.

    Mỗi tag ID có thể có một transform cố định trong world frame.
    Khi robot thấy tag, nó có thể tính được camera đang ở đâu trong world frame.

    Cách dùng:
        1. register_tag(id, x, y, z, roll, pitch, yaw) — khai báo vị trí tag
        2. compute_camera_in_world(pose) — tính vị trí camera
    """

    def __init__(self) -> None:
        """Create an empty mapping of tag IDs to world transforms."""
        self._tags: dict[int, np.ndarray] = {}
        # _tags[tag_id] = T_world_tag (ma trận 4×4)

    def register_tag(
        self,
        tag_id: int,
        x_m: float,
        y_m: float,
        z_m: float,
        roll_deg: float = 0.0,
        pitch_deg: float = 0.0,
        yaw_deg: float = 0.0,
    ) -> None:
        """register_tag — Đăng ký vị trí cố định của một tag trong world frame.

        Parameters
        ----------
        tag_id: ID của tag
        x_m, y_m, z_m: Vị trí (mét) trong world frame
        roll_deg, pitch_deg, yaw_deg: Góc xoay (độ) — thứ tự XYZ
        """
        # Chuyển độ → radian
        r = np.radians(roll_deg)
        p = np.radians(pitch_deg)
        y = np.radians(yaw_deg)

        # Ma trận xoay Rz(y) @ Ry(p) @ Rx(r)
        r_x = np.array([[1, 0, 0],
                        [0, np.cos(r), -np.sin(r)],
                        [0, np.sin(r), np.cos(r)]])
        r_y = np.array([[np.cos(p), 0, np.sin(p)],
                        [0, 1, 0],
                        [-np.sin(p), 0, np.cos(p)]])
        r_z = np.array([[np.cos(y), -np.sin(y), 0],
                        [np.sin(y), np.cos(y), 0],
                        [0, 0, 1]])
        r_mat = r_z @ r_y @ r_x

        # Tạo ma trận homogeneous 4×4
        t_vec = np.array([x_m, y_m, z_m])
        t_mat = compose_transform(r_mat, t_vec)

        self._tags[tag_id] = t_mat
        LOGGER.info(
            "Registered tag ID %d at (%.2f, %.2f, %.2f) m, rpy=(%.1f, %.1f, %.1f) deg",
            tag_id, x_m, y_m, z_m, roll_deg, pitch_deg, yaw_deg,
        )

    def get_tag_transform(self, tag_id: int) -> np.ndarray | None:
        """Lấy T_world_tag cho một tag ID."""
        return self._tags.get(tag_id)

    def compute_camera_in_world(self, pose: TagPose) -> np.ndarray | None:
        """compute_camera_in_world — Tính vị trí camera trong world frame.

        Công thức:
            T_world_camera = T_world_tag @ inv(T_camera_tag)

        Parameters
        ----------
        pose: TagPose — vị trí tag so với camera (T_camera_tag)

        Returns
        -------
        4×4 homogeneous matrix: T_world_camera, hoặc None nếu tag không có TF
        """
        t_world_tag = self._tags.get(pose.tag_id)
        if t_world_tag is None:
            return None

        # T_camera_tag = [R | t] từ pose
        t_camera_tag = compose_transform(pose.rotation_matrix, pose.translation_m)

        # Nghịch đảo: T_tag_camera = inv(T_camera_tag)
        rot = t_camera_tag[:3, :3]
        trn = t_camera_tag[:3, 3]
        t_tag_camera = np.eye(4)
        t_tag_camera[:3, :3] = rot.T       # R^{-1} = R.T
        t_tag_camera[:3, 3] = -rot.T @ trn  # -R.T @ t

        # Chuỗi: T_world_camera = T_world_tag @ T_tag_camera
        t_world_camera = t_world_tag @ t_tag_camera
        return t_world_camera

    @property
    def known_tags(self) -> list[int]:
        """Danh sách tag ID đã đăng ký."""
        return list(self._tags.keys())

