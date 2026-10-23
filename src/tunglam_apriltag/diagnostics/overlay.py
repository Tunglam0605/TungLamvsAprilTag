"""visualization/overlay.py — Vẽ thông tin lên khung hình để hiển thị.

File này vẽ mọi thứ lên ảnh trước khi hiển thị ra cửa sổ OpenCV:
1. Tag outline + center + ID label — vẽ lên từng tag
2. 3D coordinate axes (X=đỏ, Y=xanh lá, Z=xanh dương) — dùng pose 3D
3. Bảng HUD ở góc trái: FPS, Latency, bảng toạ độ x/y/z/rpy
4. Thông tin pose dưới tag

Tất cả đều dùng OpenCV drawing functions (cv2.line, cv2.putText, ...)
và vẽ TRỰC TIẾP lên mảng numpy của ảnh (in-place).
"""

from __future__ import annotations

# Diagnostics-only module.
import logging

import cv2  # Vẽ hình, chữ lên ảnh
import numpy as np  # Mảng số

from tunglam_apriltag.diagnostics.transforms import rotation_matrix_to_euler
from tunglam_apriltag.models import TagDetection, TagPose

LOGGER = logging.getLogger(__name__)

# -- Màu sắc (BGR — OpenCV dùng BGR, không phải RGB) --
# Các hằng số màu dạng tuple (B, G, R)
_COLOR_GREEN = (0, 255, 0)           # Tag outline, ID, Y axis, Pitch
_COLOR_RED = (0, 0, 255)             # X axis, Roll
_COLOR_BLUE = (255, 0, 0)            # Z axis, Yaw, pillars
_COLOR_WHITE = (255, 255, 255)       # Chữ thường
_COLOR_YELLOW = (0, 255, 255)        # FPS, Latency
_COLOR_CYAN = (255, 255, 0)          # Top face cube
_COLOR_MAGENTA = (255, 0, 255)       # Phụ
_COLOR_ORANGE = (0, 165, 255)        # Phụ

# Màu cho từng cột trong bảng HUD
# Quy tắc: X=Red, Y=Green, Z=Blue, Roll=Red (quay quanh X),
# Pitch=Green (quay quanh Y), Yaw=Blue (quay quanh Z)
_COLORS_COLUMN = [
    _COLOR_GREEN,    # ID
    _COLOR_RED,      # X
    _COLOR_GREEN,    # Y
    _COLOR_BLUE,     # Z
    _COLOR_RED,      # Roll
    _COLOR_GREEN,    # Pitch
    _COLOR_BLUE,     # Yaw
]

# Font chữ (OpenCV có sẵn)
_FONT = cv2.FONT_HERSHEY_SIMPLEX


# ---------------------------------------------------------------------------
# Hàm chính — vẽ tất cả lên frame
# ---------------------------------------------------------------------------


def draw_detections(
    frame: np.ndarray,
    detections: list[TagDetection],
    fps: float,
    latency_ms: float,
    poses: list[TagPose | None] | None = None,
    camera_matrix: np.ndarray | None = None,
    dist_coeffs: np.ndarray | None = None,
    show_fps: bool = True,
    show_latency: bool = True,
    show_hud: bool = True,
    show_tag_info: bool = True,
    show_decision_margin: bool = True,
    show_axes: bool = True,
) -> None:
    """draw_detections — Vẽ toàn bộ overlay lên frame.

    Parameters
    ----------
    frame: Ảnh BGR (sẽ bị vẽ đè lên — in-place)
    detections: Danh sách tag phát hiện được
    fps: FPS hiện tại
    latency_ms: Độ trễ (ms)
    poses: Danh sách pose (nếu có)
    camera_matrix: Ma trận intrinsic (cần cho axes 3D)
    dist_coeffs: Hệ số méo (cần cho axes 3D)
    show_fps: Hiện FPS trên HUD (theo config.display.show_fps)
    show_latency: Hiện latency trên HUD (theo config.display.show_latency)
    show_hud: Hiện/tắt toàn bộ HUD góc trái
    show_tag_info: Hiện/tắt khung, tâm, ID/margin của tag
    show_axes: Hiện/tắt trục XYZ
    """
    if dist_coeffs is None:
        dist_coeffs = np.zeros((1, 5))

    # Ghép pose theo đúng thứ tự detection.
    # Không dùng tag_id làm khóa chính vì có thể có nhiều bản in cùng ID.
    aligned_poses = _align_poses_with_detections(detections, poses)

    # Vẽ từng tag
    for det, pose in zip(detections, aligned_poses):
        if show_tag_info:
            _draw_tag_outline(frame, det)  # Khung + góc
            _draw_tag_center(frame, det)   # Tâm
            _draw_tag_label(frame, det, show_decision_margin)

        if show_axes and pose is not None:
            if camera_matrix is not None:
                _draw_3d_axes(frame, det, pose, camera_matrix, dist_coeffs)

    # Bảng HUD ở góc trái
    if show_hud:
        _draw_hud(frame, fps, latency_ms, detections, poses, show_fps, show_latency)


# ---------------------------------------------------------------------------
# Vẽ tag
# ---------------------------------------------------------------------------


def _draw_tag_outline(frame: np.ndarray, det: TagDetection) -> None:
    """Vẽ khung xanh quanh tag và đánh số 4 góc."""
    # Vẽ 4 cạnh nối 4 góc
    pts = det.corners_px.reshape((-1, 1, 2)).astype(np.int32)
    cv2.polylines(frame, [pts], isClosed=True, color=_COLOR_GREEN, thickness=2)

    # Vẽ chấm tròn + số 0-1-2-3 ở mỗi góc
    for i, (x, y) in enumerate(det.corners_px):
        center = (int(x), int(y))
        cv2.circle(frame, center, 3, _COLOR_YELLOW, -1)
        cv2.putText(
            frame, str(i), (int(x) + 4, int(y) - 4),
            _FONT, 0.4, _COLOR_WHITE, 1, cv2.LINE_AA,
        )


def _draw_tag_center(frame: np.ndarray, det: TagDetection) -> None:
    """Vẽ dấu cộng ở tâm tag."""
    cx, cy = int(det.center_px[0]), int(det.center_px[1])
    cv2.circle(frame, (cx, cy), 4, _COLOR_GREEN, -1)
    cv2.line(frame, (cx - 6, cy), (cx + 6, cy), _COLOR_GREEN, 1)
    cv2.line(frame, (cx, cy - 6), (cx, cy + 6), _COLOR_GREEN, 1)


def _draw_tag_label(
    frame: np.ndarray,
    det: TagDetection,
    show_decision_margin: bool = True,
) -> None:
    """Vẽ ID tag và decision margin phía trên tag."""
    x_min = int(np.min(det.corners_px[:, 0]))
    y_min = int(np.min(det.corners_px[:, 1]))
    label = f"ID {det.tag_id}"
    if show_decision_margin:
        label += f"  d={det.decision_margin:.1f}"
    cv2.putText(frame, label, (x_min, y_min - 8), _FONT, 0.5, _COLOR_GREEN, 2, cv2.LINE_AA)


# ---------------------------------------------------------------------------
# Vẽ trục toạ độ 3D
# ---------------------------------------------------------------------------


def _draw_3d_axes(
    frame: np.ndarray, det: TagDetection, pose: TagPose,
    camera_matrix: np.ndarray, dist_coeffs: np.ndarray,
) -> None:
    """Vẽ 3 mũi tên trục toạ độ 3D tại tâm tag.

    Trục X (đỏ) → Roll, Trục Y (xanh lá) → Pitch, Trục Z (xanh dương) → Yaw.

    Cách hoạt động:
    1. Tạo 4 điểm 3D: gốc (0,0,0) và 3 điểm trên 3 trục
    2. Dùng projectPoints để chiếu 4 điểm 3D lên ảnh 2D
    3. Vẽ mũi tên từ gốc đến mỗi điểm
    """
    fx = camera_matrix[0, 0]
    if fx > 0 and pose.translation_m[2] > 0:
        w = np.max(np.linalg.norm(det.corners_px - det.center_px, axis=1)) * 2.0
        tag_size_m = w * pose.translation_m[2] / fx
    else:
        tag_size_m = 0.05

    rvec = cv2.Rodrigues(pose.rotation_matrix)[0]

    # 4 điểm 3D trong tag frame: gốc + 3 trục
    axis_len = tag_size_m * 0.6
    axis_3d = np.array([
        [0.0, 0.0, 0.0],          # Gốc (tâm tag)
        [axis_len, 0.0, 0.0],     # Trục X (màu đỏ)
        [0.0, axis_len, 0.0],     # Trục Y (màu xanh lá)
        [0.0, 0.0, axis_len],     # Trục Z (màu xanh dương)
    ], dtype=np.float64)

    # Chiếu 3D → 2D
    a2d, _ = cv2.projectPoints(
        axis_3d, rvec, pose.translation_m, camera_matrix, dist_coeffs,
    )
    a2d = a2d.squeeze().astype(np.int32)
    origin = tuple(a2d[0])

    # Vẽ 3 mũi tên + nhãn
    for i, (pt, color, label) in enumerate(zip(
        a2d[1:], [_COLOR_RED, _COLOR_GREEN, _COLOR_BLUE], ["X", "Y", "Z"]
    )):
        cv2.arrowedLine(frame, origin, tuple(pt), color, 2, cv2.LINE_AA, tipLength=0.2)
        cv2.putText(frame, label, (pt[0] + 4, pt[1] - 4), _FONT, 0.5, color, 2, cv2.LINE_AA)


# ---------------------------------------------------------------------------
# Vẽ thông tin pose dưới tag
# ---------------------------------------------------------------------------


def _draw_pose_info(frame: np.ndarray, det: TagDetection, pose: TagPose) -> None:
    """Vẽ translation và Euler angles bên dưới tag."""
    t = pose.translation_m
    roll, pitch, yaw = rotation_matrix_to_euler(pose.rotation_matrix)

    cx = int(det.center_px[0])
    y_base = int(np.max(det.corners_px[:, 1])) + 18
    dy = 16

    lines = [
        f"cam: x={t[0]:.2f} y={t[1]:.2f} z={t[2]:.2f} m",
        f"rpy: {np.degrees(roll):.1f} {np.degrees(pitch):.1f} {np.degrees(yaw):.1f} deg",
    ]
    for i, line in enumerate(lines):
        cv2.putText(
            frame, line, (cx - 60, y_base + i * dy),
            _FONT, 0.4, _COLOR_YELLOW, 1, cv2.LINE_AA,
        )


# ---------------------------------------------------------------------------
# Vẽ HUD (FPS, latency, bảng toạ độ)
# ---------------------------------------------------------------------------


def _draw_hud(
    frame: np.ndarray,
    fps: float,
    latency_ms: float,
    detections: list[TagDetection] | None = None,
    poses: list[TagPose | None] | None = None,
    show_fps: bool = True,
    show_latency: bool = True,
) -> None:
    """Vẽ bảng thông tin ở góc trái màn hình.

    Gồm:
    - FPS
    - Latency (ms)
    - Bảng ID + X + Y + Z + Roll + Pitch + Yaw (mỗi cột một màu)
    """
    x0, y0 = 8, 22      # Toạ độ góc trên-trái
    dy = 18              # Khoảng cách giữa các dòng
    # Toạ độ x của từng cột (đã dãn rộng để Roll/Pitch/Yaw không bị đè)
    col_x = [x0, x0 + 32, x0 + 70, x0 + 108, x0 + 154, x0 + 198, x0 + 244]

    # -- Dòng 1: FPS (tôn trọng config) --
    line_n = 0
    if show_fps:
        cv2.putText(frame, f"FPS: {fps:.1f}", (x0, y0), _FONT, 0.55, _COLOR_YELLOW, 2, cv2.LINE_AA)
        line_n += 1
    else:
        pass  # Không vẽ FPS

    # -- Dòng 2: Latency (tôn trọng config) --
    if show_latency:
        cv2.putText(
            frame, f"Latency: {latency_ms:.1f} ms",
            (x0, y0 + line_n * dy), _FONT, 0.55, _COLOR_YELLOW, 2, cv2.LINE_AA,
        )
        line_n += 1

    y_table = y0 + (line_n + 1) * dy  # Vị trí bắt đầu bảng

    # -- Nếu có pose → vẽ bảng --
    if poses:
        detections = detections or []
        aligned_poses = _align_poses_with_detections(detections, poses)

        # Tiêu đề cột
        headers = ["ID", "X", "Y", "Z", "Roll", "Pitch", "Yaw"]
        for i, h in enumerate(headers):
            cv2.putText(
                frame, h, (col_x[i], y_table),
                _FONT, 0.45, _COLOR_GREEN, 1, cv2.LINE_AA,
            )

        # Gạch ngang phân cách
        sep_y = y_table + 4
        cv2.line(frame, (x0, sep_y), (col_x[-1] + 50, sep_y), _COLOR_GREEN, 1)

        # Dữ liệu từng tag
        y_row = y_table + dy
        for det, p in zip(detections, aligned_poses):
            if p is None:
                continue
            roll, pitch, yaw = rotation_matrix_to_euler(p.rotation_matrix)

            # 7 giá trị: ID, X, Y, Z, Roll, Pitch, Yaw
            row_data = [
                f"{p.tag_id:2d}",
                f"{p.translation_m[0]:.2f}",
                f"{p.translation_m[1]:.2f}",
                f"{p.translation_m[2]:.2f}",
                f"{np.degrees(roll):.1f}",
                f"{np.degrees(pitch):.1f}",
                f"{np.degrees(yaw):.1f}",
            ]
            # Vẽ từng cột với màu tương ứng
            for i, val in enumerate(row_data):
                cv2.putText(
                    frame, val, (col_x[i], y_row),
                    _FONT, 0.45, _COLORS_COLUMN[i], 1, cv2.LINE_AA,
                )
            y_row += dy

        # Dòng đơn vị
        cv2.putText(frame, "(m)", (col_x[1], y_row), _FONT, 0.35, _COLOR_CYAN, 1, cv2.LINE_AA)
        cv2.putText(frame, "(deg)", (col_x[4], y_row), _FONT, 0.35, _COLOR_CYAN, 1, cv2.LINE_AA)

    else:
        # Không có pose → chỉ hiện số lượng tag
        y_info = y0 + 2 * dy + 4
        n = len(detections) if detections else 0
        cv2.putText(
            frame, f"Tags detected: {n}",
            (x0, y_info), _FONT, 0.5, _COLOR_WHITE, 1, cv2.LINE_AA,
        )
        cv2.putText(
            frame, "(no pose - no calibration)",
            (x0, y_info + dy), _FONT, 0.4, _COLOR_YELLOW, 1, cv2.LINE_AA,
        )


def _align_poses_with_detections(
    detections: list[TagDetection],
    poses: list[TagPose | None] | None,
) -> list[TagPose | None]:
    """Ghép pose với detection.

    App truyền poses cùng thứ tự với detections. Cách này đúng cả khi có nhiều
    bản in cùng tag_id. Nhánh fallback giữ tương thích với code cũ.
    """
    if not poses:
        return [None] * len(detections)

    if len(poses) == len(detections):
        return list(poses)

    pose_map = {pose.tag_id: pose for pose in poses if pose is not None}
    return [pose_map.get(det.tag_id) for det in detections]

