"""geometry/transforms.py — Các phép biến đổi hình học giữa các hệ toạ độ.

Các khái niệm cơ bản:
- Rotation matrix (ma trận xoay): ma trận 3×3 biểu diễn sự xoay trong không gian.
  Là "biểu diễn chuẩn" trong toàn bộ project. Các tính chất:
  + Là ma trận trực giao: R.T @ R = I
  + Det(R) = +1
  + Gọi là "SO(3)" trong toán học

- Euler angles (góc Euler): biểu diễn xoay bằng 3 góc:
  + Roll (φ): xoay quanh trục X — giống nghiêng đầu sang trái/phải
  + Pitch (θ): xoay quanh trục Y — giống gật đầu
  + Yaw (ψ): xoay quanh trục Z — giống lắc đầu
  Có nhiều quy ước khác nhau về thứ tự xoay. Project này dùng "sxyz" (XYZ cố định).
  Công thức: R = Rz(yaw) @ Ry(pitch) @ Rx(roll)

- Rodrigues vector: cách biểu diễn xoay bằng vector 3 phần tử.
  Hướng của vector = trục xoay, độ dài = góc xoay (radian).
  OpenCV solvePnP trả về dạng này. Cần chuyển sang rotation matrix.

- Homogeneous transform (ma trận đồng nhất): ma trận 4×4 kết hợp xoay và tịnh tiến.
  Dạng: [[R, t], [0, 0, 0, 1]]
  Dùng trong TF manager để biểu diễn vị trí của tag trong world frame.

Ý nghĩa từng thư viện:
- cv2.Rodrigues: Chuyển giữa rotation vector và rotation matrix
- numpy: Ma trận và các phép tính đại số tuyến tính
"""

from __future__ import annotations

# Diagnostics-only module.
import cv2  # cv2.Rodrigues — chuyển rvec ↔ rotation matrix
import numpy as np

# ---------------------------------------------------------------------------
# Rotation matrix validation
# ---------------------------------------------------------------------------


def is_valid_rotation_matrix(r_mat: np.ndarray, tol: float = 1e-6) -> bool:
    """is_valid_rotation_matrix — Kiểm tra ma trận xoay có hợp lệ không.

    Một ma trận xoay hợp lệ (SO(3)) phải thoả:
    1. Shape (3, 3)
    2. Không chứa NaN/Inf
    3. R.T @ R ≈ I (trực giao)
    4. det(R) ≈ +1

    Parameters
    ----------
    r_mat: Ma trận 3×3
    tol: Sai số cho phép

    Returns
    -------
    True nếu là SO(3) hợp lệ
    """
    if r_mat.shape != (3, 3):
        return False
    if not np.all(np.isfinite(r_mat)):
        return False

    # Kiểm tra tính trực giao: R.T @ R phải ≈ I (ma trận đơn vị)
    rtr = r_mat.T @ r_mat
    if np.max(np.abs(rtr - np.eye(3))) > tol:
        return False

    # Kiểm tra định thức ≈ +1
    if abs(np.linalg.det(r_mat) - 1.0) > tol:
        return False

    return True


# ---------------------------------------------------------------------------
# Chuyển đổi rotation vector (Rodrigues) ↔ rotation matrix
# ---------------------------------------------------------------------------


def rvec_to_rotation_matrix(rvec: np.ndarray) -> np.ndarray:
    """rvec_to_rotation_matrix — Chuyển rotation vector → ma trận 3×3.

    solvePnP trả về rvec dạng Rodrigues vector. Hàm này chuyển sang
    rotation matrix để dễ sử dụng trong các phép tính khác.

    Công thức: R = I + sin(θ)*[n]× + (1-cos(θ))*[n]×²
    Trong đó: θ = ||rvec||, n = rvec / θ, [n]× = ma trận skew-symmetric
    """
    r = rvec.reshape(3, 1)
    result, _ = cv2.Rodrigues(r)  # OpenCV làm hết
    return result


# ---------------------------------------------------------------------------
# Quaternion helpers
# ---------------------------------------------------------------------------


def rotation_matrix_to_quaternion(r_mat: np.ndarray) -> np.ndarray:
    """rotation_matrix_to_quaternion — Chuyển ma trận xoay 3×3 sang quaternion.

    Project dùng quaternion theo thứ tự [w, x, y, z], trong đó:
    - w: phần vô hướng
    - x, y, z: phần vector

    Quaternion luôn được normalize để dùng an toàn cho SLERP.
    """
    if r_mat.shape != (3, 3):
        raise ValueError(f"rotation matrix must be (3, 3), got {r_mat.shape}")

    trace = float(np.trace(r_mat))
    if trace > 0.0:
        scale = np.sqrt(trace + 1.0) * 2.0
        quat = np.array([
            0.25 * scale,
            (r_mat[2, 1] - r_mat[1, 2]) / scale,
            (r_mat[0, 2] - r_mat[2, 0]) / scale,
            (r_mat[1, 0] - r_mat[0, 1]) / scale,
        ], dtype=np.float64)
    else:
        diag_index = int(np.argmax(np.diag(r_mat)))
        if diag_index == 0:
            scale = np.sqrt(1.0 + r_mat[0, 0] - r_mat[1, 1] - r_mat[2, 2]) * 2.0
            quat = np.array([
                (r_mat[2, 1] - r_mat[1, 2]) / scale,
                0.25 * scale,
                (r_mat[0, 1] + r_mat[1, 0]) / scale,
                (r_mat[0, 2] + r_mat[2, 0]) / scale,
            ], dtype=np.float64)
        elif diag_index == 1:
            scale = np.sqrt(1.0 + r_mat[1, 1] - r_mat[0, 0] - r_mat[2, 2]) * 2.0
            quat = np.array([
                (r_mat[0, 2] - r_mat[2, 0]) / scale,
                (r_mat[0, 1] + r_mat[1, 0]) / scale,
                0.25 * scale,
                (r_mat[1, 2] + r_mat[2, 1]) / scale,
            ], dtype=np.float64)
        else:
            scale = np.sqrt(1.0 + r_mat[2, 2] - r_mat[0, 0] - r_mat[1, 1]) * 2.0
            quat = np.array([
                (r_mat[1, 0] - r_mat[0, 1]) / scale,
                (r_mat[0, 2] + r_mat[2, 0]) / scale,
                (r_mat[1, 2] + r_mat[2, 1]) / scale,
                0.25 * scale,
            ], dtype=np.float64)

    return normalize_quaternion(quat)


def quaternion_to_rotation_matrix(quat: np.ndarray) -> np.ndarray:
    """quaternion_to_rotation_matrix — Chuyển quaternion [w, x, y, z] về ma trận SO(3)."""
    w, x, y, z = normalize_quaternion(quat)

    return np.array([
        [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
        [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
        [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
    ], dtype=np.float64)


def normalize_quaternion(quat: np.ndarray) -> np.ndarray:
    """normalize_quaternion — Chuẩn hoá quaternion về độ dài 1."""
    q = np.asarray(quat, dtype=np.float64).reshape(4)
    norm = np.linalg.norm(q)
    if norm <= 0.0 or not np.isfinite(norm):
        raise ValueError("quaternion norm must be finite and positive")
    return q / norm


def slerp_quaternion(q0: np.ndarray, q1: np.ndarray, amount: float) -> np.ndarray:
    """slerp_quaternion — Nội suy cầu giữa hai quaternion.

    amount = 0 trả về q0, amount = 1 trả về q1. PoseFilter dùng amount = 1 - alpha:
    alpha càng lớn thì càng giữ lại hướng cũ, alpha càng nhỏ thì càng bám hướng mới.
    """
    start = normalize_quaternion(q0)
    end = normalize_quaternion(q1)
    t = float(np.clip(amount, 0.0, 1.0))

    dot = float(np.dot(start, end))
    if dot < 0.0:
        end = -end
        dot = -dot

    if dot > 0.9995:
        return normalize_quaternion(start + t * (end - start))

    theta_0 = np.arccos(np.clip(dot, -1.0, 1.0))
    sin_theta_0 = np.sin(theta_0)
    theta = theta_0 * t
    sin_theta = np.sin(theta)

    scale_start = np.cos(theta) - dot * sin_theta / sin_theta_0
    scale_end = sin_theta / sin_theta_0
    return normalize_quaternion(scale_start * start + scale_end * end)


# ---------------------------------------------------------------------------
# Euler angles
# ---------------------------------------------------------------------------


def rotation_matrix_to_euler(r_mat: np.ndarray, axes: str = "sxyz") -> tuple[float, float, float]:
    """rotation_matrix_to_euler — Chuyển rotation matrix → 3 góc Euler.

    Dùng quy ước "sxyz" (XYZ cố định):
        R = Rz(yaw) @ Ry(pitch) @ Rx(roll)

    Parameters
    ----------
    r_mat: Rotation matrix 3×3
    axes: Quy ước Euler (hiện chỉ hỗ trợ "sxyz")

    Returns
    -------
    (roll, pitch, yaw) — đơn vị RADIAN
    """
    if axes != "sxyz":
        raise ValueError(f"Only 'sxyz' convention is implemented, got '{axes}'")

    # Công thức phân tích R = Rz @ Ry @ Rx
    sy = np.sqrt(r_mat[0, 0] ** 2 + r_mat[1, 0] ** 2)
    singular = sy < 1e-6  # Gimbal lock? (pitch ≈ ±90°)

    if not singular:
        roll = np.arctan2(r_mat[2, 1], r_mat[2, 2])
        pitch = np.arctan2(-r_mat[2, 0], sy)
        yaw = np.arctan2(r_mat[1, 0], r_mat[0, 0])
    else:
        # Gimbal lock — pitch = ±90°, roll và yaw cùng trục
        roll = np.arctan2(-r_mat[1, 2], r_mat[1, 1])
        pitch = np.arctan2(-r_mat[2, 0], sy)
        yaw = 0.0

    return roll, pitch, yaw


# ---------------------------------------------------------------------------
# Homogeneous transform
# ---------------------------------------------------------------------------


def compose_transform(r_mat: np.ndarray, t_vec: np.ndarray) -> np.ndarray:
    """compose_transform — Kết hợp rotation + translation → ma trận 4×4.

    Dùng trong TF manager để biểu diễn vị trí tag trong world frame.

    Kết quả:
        T = [[R   t],
             [0   1]]

    Parameters
    ----------
    r_mat: Rotation matrix 3×3
    t_vec: Translation vector (3,)

    Returns
    -------
    Homogeneous matrix 4×4
    """
    t_result = np.eye(4)
    t_result[:3, :3] = r_mat
    t_result[:3, 3] = t_vec.flatten()
    return t_result

