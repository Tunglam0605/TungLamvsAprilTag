"""Coordinate frame transforms and rotation utilities.

All internal pose data uses **rotation matrices** as the canonical
representation.  Euler angles are only used for display or when a
protocol requires them — and the convention must be explicitly stated.
"""

from __future__ import annotations

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# Rotation matrix validation
# ---------------------------------------------------------------------------


def is_valid_rotation_matrix(r_mat: np.ndarray, tol: float = 1e-6) -> bool:
    """Check whether *r_mat* is a valid SO(3) rotation matrix.

    Validates shape (3, 3), det ≈ +1, and R.T @ R ≈ I.

    Parameters
    ----------
    r_mat:
        Matrix to validate.
    tol:
        Tolerance for orthogonality and determinant checks.

    Returns
    -------
    ``True`` if *r_mat* is a valid rotation matrix.
    """
    if r_mat.shape != (3, 3):
        return False
    if not np.all(np.isfinite(r_mat)):
        return False

    rtr = r_mat.T @ r_mat
    if np.max(np.abs(rtr - np.eye(3))) > tol:
        return False
    if abs(np.linalg.det(r_mat) - 1.0) > tol:
        return False

    return True


# ---------------------------------------------------------------------------
# Conversion helpers
# ---------------------------------------------------------------------------


def rvec_to_rotation_matrix(rvec: np.ndarray) -> np.ndarray:
    """Convert an OpenCV rotation vector (Rodrigues) to a 3×3 matrix.

    Parameters
    ----------
    rvec:
        Rotation vector, shape (3,) or (3, 1).

    Returns
    -------
    3×3 rotation matrix.
    """
    r = rvec.reshape(3, 1)
    result, _ = cv2.Rodrigues(r)
    return result


def rotation_matrix_to_euler(r_mat: np.ndarray, axes: str = "sxyz") -> tuple[float, float, float]:
    """Decompose a rotation matrix into Euler angles (radians).

    Parameters
    ----------
    r_mat:
        3×3 rotation matrix.
    axes:
        Euler convention — only ``"sxyz"`` (static XYZ) is implemented.

    Returns
    -------
    (roll, pitch, yaw) in radians.
    """
    if axes != "sxyz":
        raise ValueError(f"Only 'sxyz' convention is implemented, got '{axes}'")

    sy = np.sqrt(r_mat[0, 0] ** 2 + r_mat[1, 0] ** 2)
    singular = sy < 1e-6

    if not singular:
        roll = np.arctan2(r_mat[2, 1], r_mat[2, 2])
        pitch = np.arctan2(-r_mat[2, 0], sy)
        yaw = np.arctan2(r_mat[1, 0], r_mat[0, 0])
    else:
        roll = np.arctan2(-r_mat[1, 2], r_mat[1, 1])
        pitch = np.arctan2(-r_mat[2, 0], sy)
        yaw = 0.0

    return roll, pitch, yaw


# ---------------------------------------------------------------------------
# Transform composition
# ---------------------------------------------------------------------------


def compose_transform(r_mat: np.ndarray, t_vec: np.ndarray) -> np.ndarray:
    """Compose rotation and translation into a 4×4 homogeneous matrix.

    ``T = [[R, t], [0, 0, 0, 1]]``
    """
    t_result = np.eye(4)
    t_result[:3, :3] = r_mat
    t_result[:3, 3] = t_vec.flatten()
    return t_result
