"""Visualization and debug overlay.

Draws detection results (tag ID, corners, center), 3D pose cube,
Euler angles, FPS, and latency on the frame.
"""

from __future__ import annotations

import logging

import cv2
import numpy as np

from tunglam_apriltag.geometry.transforms import rotation_matrix_to_euler
from tunglam_apriltag.models import TagDetection, TagPose

LOGGER = logging.getLogger(__name__)

# -- Colour constants (BGR) ----------------------------------------------------
_COLOR_GREEN = (0, 255, 0)
_COLOR_RED = (0, 0, 255)
_COLOR_BLUE = (255, 0, 0)
_COLOR_WHITE = (255, 255, 255)
_COLOR_YELLOW = (0, 255, 255)
_COLOR_CYAN = (255, 255, 0)
_COLOR_MAGENTA = (255, 0, 255)
_FONT = cv2.FONT_HERSHEY_SIMPLEX


def draw_detections(
    frame: np.ndarray,
    detections: list[TagDetection],
    fps: float,
    latency_ms: float,
    poses: list[TagPose] | None = None,
    camera_matrix: np.ndarray | None = None,
    dist_coeffs: np.ndarray | None = None,
) -> None:
    """Draw detection and pose overlays on the frame (in-place).

    Parameters
    ----------
    frame:
        BGR frame, shape (H, W, 3).  Modified in-place.
    detections:
        List of detections to visualise.
    fps:
        Current processing FPS.
    latency_ms:
        Current end-to-end latency in milliseconds.
    poses:
        Optional list of corresponding poses for each detection.
    camera_matrix:
        3×3 camera intrinsic matrix (required for cube projection).
    dist_coeffs:
        Distortion coefficients (1×N) or None.
    """
    if dist_coeffs is None:
        dist_coeffs = np.zeros((1, 5))

    pose_map: dict[int, TagPose] = {}
    if poses:
        pose_map = {p.tag_id: p for p in poses}

    for det in detections:
        _draw_tag_outline(frame, det)
        _draw_tag_center(frame, det)
        _draw_tag_label(frame, det)

        pose = pose_map.get(det.tag_id)
        if pose is not None:
            if camera_matrix is not None:
                _draw_3d_cube(frame, det, pose, camera_matrix, dist_coeffs)
            _draw_pose_info(frame, det, pose)

    _draw_hud(frame, fps, latency_ms)


def _draw_tag_outline(frame: np.ndarray, det: TagDetection) -> None:
    """Draw the tag quadrilateral and corner indices."""
    pts = det.corners_px.reshape((-1, 1, 2)).astype(np.int32)
    cv2.polylines(frame, [pts], isClosed=True, color=_COLOR_GREEN, thickness=2)

    for i, (x, y) in enumerate(det.corners_px):
        center = (int(x), int(y))
        cv2.circle(frame, center, 3, _COLOR_YELLOW, -1)
        cv2.putText(
            frame,
            str(i),
            (int(x) + 4, int(y) - 4),
            _FONT,
            0.4,
            _COLOR_WHITE,
            1,
            cv2.LINE_AA,
        )


def _draw_tag_center(frame: np.ndarray, det: TagDetection) -> None:
    """Draw the tag center as a cross."""
    cx, cy = int(det.center_px[0]), int(det.center_px[1])
    cv2.circle(frame, (cx, cy), 4, _COLOR_GREEN, -1)
    cv2.line(frame, (cx - 6, cy), (cx + 6, cy), _COLOR_GREEN, 1)
    cv2.line(frame, (cx, cy - 6), (cx, cy + 6), _COLOR_GREEN, 1)


def _draw_tag_label(frame: np.ndarray, det: TagDetection) -> None:
    """Draw tag ID and decision margin above the tag."""
    x_min = int(np.min(det.corners_px[:, 0]))
    y_min = int(np.min(det.corners_px[:, 1]))
    label = f"ID {det.tag_id}  d={det.decision_margin:.1f}"
    cv2.putText(frame, label, (x_min, y_min - 8), _FONT, 0.5, _COLOR_GREEN, 2, cv2.LINE_AA)


def _draw_3d_cube(
    frame: np.ndarray,
    det: TagDetection,
    pose: TagPose,
    camera_matrix: np.ndarray,
    dist_coeffs: np.ndarray,
) -> None:
    """Draw a 3D wireframe cube on the tag showing its orientation.

    The cube is centred on the tag with side length = tag_size * 0.8
    so it fits within the tag boundary.
    """
    # Estimate tag size from translation z and camera fx
    # tag_size_px ≈ fx * tag_size_m / z  →  tag_size_m ≈ corner_px * z / fx
    corners_px = det.corners_px
    side_px = np.max(np.linalg.norm(corners_px - det.center_px, axis=1)) * 2.0
    fx = camera_matrix[0, 0]
    if fx > 0 and pose.translation_m[2] > 0:
        tag_size_m = side_px * pose.translation_m[2] / fx
    else:
        tag_size_m = 0.05

    half = tag_size_m * 0.5

    # 8 vertices of a cube centred at origin in tag frame
    cube_3d = np.array([
        [-half, -half, -half],  # 0 back-bottom-left
        [half, -half, -half],   # 1 back-bottom-right
        [half, half, -half],    # 2 back-top-right
        [-half, half, -half],   # 3 back-top-left
        [-half, -half, half],   # 4 front-bottom-left
        [half, -half, half],    # 5 front-bottom-right
        [half, half, half],     # 6 front-top-right
        [-half, half, half],    # 7 front-top-left
    ], dtype=np.float64)

    # Project to 2D
    img_pts, _ = cv2.projectPoints(
        cube_3d,
        cv2.Rodrigues(pose.rotation_matrix)[0],
        pose.translation_m,
        camera_matrix,
        dist_coeffs,
    )
    img_pts = img_pts.squeeze().astype(np.int32)

    # Draw back face in green, front face in cyan
    back_edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    front_edges = [(4, 5), (5, 6), (6, 7), (7, 4)]
    conn_edges = [(0, 4), (1, 5), (2, 6), (3, 7)]

    for s, e in back_edges:
        cv2.line(frame, img_pts[s], img_pts[e], _COLOR_GREEN, 2, cv2.LINE_AA)
    for s, e in conn_edges:
        cv2.line(frame, img_pts[s], img_pts[e], _COLOR_YELLOW, 2, cv2.LINE_AA)
    for s, e in front_edges:
        cv2.line(frame, img_pts[s], img_pts[e], _COLOR_CYAN, 2, cv2.LINE_AA)

    # Draw coordinate axes at cube centre (X=blue, Y=magenta, Z=red)
    axis_len = tag_size_m * 0.8
    axis_3d = np.array([
        [0.0, 0.0, 0.0],
        [axis_len, 0.0, 0.0],
        [0.0, axis_len, 0.0],
        [0.0, 0.0, axis_len],
    ], dtype=np.float64)
    axis_2d, _ = cv2.projectPoints(
        axis_3d,
        cv2.Rodrigues(pose.rotation_matrix)[0],
        pose.translation_m,
        camera_matrix,
        dist_coeffs,
    )
    axis_2d = axis_2d.squeeze().astype(np.int32)
    origin = tuple(axis_2d[0])
    colours = [_COLOR_BLUE, _COLOR_MAGENTA, _COLOR_RED]
    labels = ["X", "Y", "Z"]
    for i, (pt, color, label) in enumerate(zip(axis_2d[1:], colours, labels)):
        cv2.arrowedLine(frame, origin, tuple(pt), color, 2, cv2.LINE_AA, tipLength=0.2)
        cv2.putText(frame, label, (pt[0] + 4, pt[1] - 4), _FONT, 0.5, color, 2, cv2.LINE_AA)


def _draw_pose_info(frame: np.ndarray, det: TagDetection, pose: TagPose) -> None:
    """Draw translation and Euler angles below the tag."""
    t = pose.translation_m
    roll, pitch, yaw = rotation_matrix_to_euler(pose.rotation_matrix)

    cx = int(det.center_px[0])
    y_base = int(np.max(det.corners_px[:, 1])) + 18
    dy = 16

    lines = [
        f"x={t[0]:.2f} y={t[1]:.2f} z={t[2]:.2f} m",
        f"roll={np.degrees(roll):.1f} pitch={np.degrees(pitch):.1f} yaw={np.degrees(yaw):.1f} deg",
    ]
    for i, line in enumerate(lines):
        y = y_base + i * dy
        cv2.putText(frame, line, (cx - 60, y), _FONT, 0.4, _COLOR_YELLOW, 1, cv2.LINE_AA)


def _draw_hud(frame: np.ndarray, fps: float, latency_ms: float) -> None:
    """Draw FPS and latency HUD in the top-left corner."""
    lines = [
        f"FPS: {fps:.1f}",
        f"Latency: {latency_ms:.1f} ms",
    ]
    for i, line in enumerate(lines):
        y = 24 + i * 22
        cv2.putText(frame, line, (8, y), _FONT, 0.55, _COLOR_YELLOW, 2, cv2.LINE_AA)
