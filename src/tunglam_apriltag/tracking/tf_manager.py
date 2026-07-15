"""Transform (TF) manager for tag coordinate frames.

Stores the fixed world-frame transform for each tag ID and computes
the camera-to-world chain:

    T_world_camera = T_world_tag @ inv(T_camera_tag)

This allows the system to report where the camera is relative to the
known tag positions.
"""

from __future__ import annotations

import logging

import numpy as np

from tunglam_apriltag.geometry.transforms import compose_transform
from tunglam_apriltag.models import TagPose

LOGGER = logging.getLogger(__name__)


class TagTransform:
    """A fixed 4x4 homogeneous transform for a specific tag ID.

    Attributes
    ----------
    tag_id:
        The AprilTag ID this transform applies to.
    transform:
        4x4 homogeneous matrix: T_world_tag.
    """

    def __init__(self, tag_id: int, transform: np.ndarray) -> None:
        self.tag_id = tag_id
        self.transform = transform


class TfManager:
    """Manages transforms between world, tag, and camera frames.

    Each known tag ID has a fixed transform (T_world_tag) defining where
    that tag is located in the world/robot frame.

    The manager computes:
        T_world_camera = T_world_tag @ inv(T_camera_tag)
    """

    def __init__(self) -> None:
        self._tags: dict[int, np.ndarray] = {}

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
        """Register a fixed world-frame transform for a tag ID.

        Parameters
        ----------
        tag_id:
            The AprilTag ID.
        x_m, y_m, z_m:
            Translation in metres.
        roll_deg, pitch_deg, yaw_deg:
            Euler angles in degrees (XYZ order: Rz(yaw) @ Ry(pitch) @ Rx(roll)).
        """
        r = np.radians(roll_deg)
        p = np.radians(pitch_deg)
        y = np.radians(yaw_deg)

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
        t_vec = np.array([x_m, y_m, z_m])
        t_mat = compose_transform(r_mat, t_vec)

        self._tags[tag_id] = t_mat
        LOGGER.info(
            "Registered tag ID %d at (%.2f, %.2f, %.2f) m, rpy=(%.1f, %.1f, %.1f) deg",
            tag_id, x_m, y_m, z_m, roll_deg, pitch_deg, yaw_deg,
        )

    def get_tag_transform(self, tag_id: int) -> np.ndarray | None:
        """Get the fixed world-frame transform for a tag ID."""
        return self._tags.get(tag_id)

    def compute_camera_in_world(self, pose: TagPose) -> np.ndarray | None:
        """Compute the camera's pose in the world frame.

        T_world_camera = T_world_tag @ inv(T_camera_tag)
        """
        t_world_tag = self._tags.get(pose.tag_id)
        if t_world_tag is None:
            return None

        t_camera_tag = compose_transform(pose.rotation_matrix, pose.translation_m)

        # Invert T_camera_tag to get T_tag_camera
        rot = t_camera_tag[:3, :3]
        trn = t_camera_tag[:3, 3]
        t_tag_camera = np.eye(4)
        t_tag_camera[:3, :3] = rot.T
        t_tag_camera[:3, 3] = -rot.T @ trn

        t_world_camera = t_world_tag @ t_tag_camera
        return t_world_camera

    @property
    def known_tags(self) -> list[int]:
        return list(self._tags.keys())
