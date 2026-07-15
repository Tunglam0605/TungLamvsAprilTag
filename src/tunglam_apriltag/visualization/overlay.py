"""Visualization and debug overlay.

Draws detection results (tag ID, corners, center), 3D pose cube,
Euler angles, world-frame TF info, FPS, and latency.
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
_COLOR_ORANGE = (0, 165, 255)

# Colours per column: ID, X, Y, Z, Roll, Pitch, Yaw
_COLORS_COLUMN = [
    _COLOR_GREEN,    # ID
    _COLOR_RED,      # X
    _COLOR_BLUE,     # Y
    _COLOR_YELLOW,   # Z
    _COLOR_MAGENTA,  # Roll
    _COLOR_ORANGE,   # Pitch
    _COLOR_CYAN,     # Yaw
]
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
    """Draw detection and pose overlays on the frame (in-place)."""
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

    _draw_hud(frame, fps, latency_ms, detections, poses)


def _draw_tag_outline(frame: np.ndarray, det: TagDetection) -> None:
    """Draw the tag quadrilateral and corner indices."""
    pts = det.corners_px.reshape((-1, 1, 2)).astype(np.int32)
    cv2.polylines(frame, [pts], isClosed=True, color=_COLOR_GREEN, thickness=2)

    for i, (x, y) in enumerate(det.corners_px):
        center = (int(x), int(y))
        cv2.circle(frame, center, 3, _COLOR_YELLOW, -1)
        cv2.putText(
            frame, str(i), (int(x) + 4, int(y) - 4),
            _FONT, 0.4, _COLOR_WHITE, 1, cv2.LINE_AA,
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
    frame: np.ndarray, det: TagDetection, pose: TagPose,
    camera_matrix: np.ndarray, dist_coeffs: np.ndarray,
) -> None:
    """Draw a 3D cube whose bottom face EXACTLY matches the detected tag.

    The 4 corners of the tag ARE the bottom face of the cube.
    Cube height = tag size, projecting upward (z-axis in tag frame).
    """
    # Use the actual 4 tag corners as the bottom face in 3D.
    # The object points used by solvePnP were:
    #   [-s/2, -s/2, 0], [s/2, -s/2, 0], [s/2, s/2, 0], [-s/2, s/2, 0]
    # We project the same points to get the bottom face...
    # BUT we already have the det.corners_px in 2D.
    #
    # For the top face we need 3D points offset in +z by tag_size_m.
    # Estimate tag_size_m from the pose translation and camera fx:

    corners_px = det.corners_px
    side_px = np.max(np.linalg.norm(corners_px - det.center_px, axis=1)) * 2.0
    fx = camera_matrix[0, 0]
    tag_size_m = (
        side_px * pose.translation_m[2] / fx
        if fx > 0 and pose.translation_m[2] > 0
        else 0.05
    )
    half = tag_size_m * 0.5

    # 8 vertices in tag frame: bottom at z=0, top at z=tag_size_m
    # Order matches tag corner order: BL, BR, TR, TL
    obj_pts = np.array([
        [-half, -half, 0.0], [ half, -half, 0.0],  # bottom
        [ half,  half, 0.0], [-half,  half, 0.0],
        [-half, -half, tag_size_m], [ half, -half, tag_size_m],  # top
        [ half,  half, tag_size_m], [-half,  half, tag_size_m],
    ], dtype=np.float64)

    rvec = cv2.Rodrigues(pose.rotation_matrix)[0]
    proj, _ = cv2.projectPoints(obj_pts, rvec, pose.translation_m, camera_matrix, dist_coeffs)
    proj = proj.squeeze().astype(np.int32)

    # Bottom face = directly overlay the detected tag corners (green)
    # Using the 4 projected corners for consistency
    b_edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    t_edges = [(4, 5), (5, 6), (6, 7), (7, 4)]
    v_edges = [(0, 4), (1, 5), (2, 6), (3, 7)]

    for s, e in b_edges:
        cv2.line(frame, proj[s], proj[e], _COLOR_GREEN, 2, cv2.LINE_AA)
    for s, e in v_edges:
        cv2.line(frame, proj[s], proj[e], _COLOR_YELLOW, 2, cv2.LINE_AA)
    for s, e in t_edges:
        cv2.line(frame, proj[s], proj[e], _COLOR_CYAN, 2, cv2.LINE_AA)

    # Draw coordinate axes at tag centre, extending upward
    axis_len = tag_size_m * 0.5
    axis_3d = np.array([
        [0.0, 0.0, 0.0], [axis_len, 0.0, 0.0],
        [0.0, axis_len, 0.0], [0.0, 0.0, axis_len],
    ], dtype=np.float64)
    a2d, _ = cv2.projectPoints(axis_3d, rvec, pose.translation_m, camera_matrix, dist_coeffs)
    a2d = a2d.squeeze().astype(np.int32)
    origin = tuple(a2d[0])
    for i, (pt, color, label) in enumerate(zip(
        a2d[1:], [_COLOR_BLUE, _COLOR_MAGENTA, _COLOR_RED], ["X", "Y", "Z"]
    )):
        cv2.arrowedLine(frame, origin, tuple(pt), color, 2, cv2.LINE_AA, tipLength=0.2)
        cv2.putText(frame, label, (pt[0] + 4, pt[1] - 4), _FONT, 0.5, color, 2, cv2.LINE_AA)


def _draw_pose_info(frame: np.ndarray, det: TagDetection, pose: TagPose) -> None:
    """Draw camera-frame translation and Euler angles below the tag."""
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


def _draw_hud(
    frame: np.ndarray,
    fps: float,
    latency_ms: float,
    detections: list[TagDetection] | None = None,
    poses: list[TagPose] | None = None,
) -> None:
    """Draw FPS, latency, and per-tag pose table in the top-left corner."""
    x0, y0 = 8, 22
    dy = 18
    col_x = [x0, x0 + 32, x0 + 70, x0 + 108, x0 + 146, x0 + 178, x0 + 210]

    # -- FPS + Latency --
    cv2.putText(frame, f"FPS: {fps:.1f}", (x0, y0), _FONT, 0.55, _COLOR_YELLOW, 2, cv2.LINE_AA)
    cv2.putText(
        frame, f"Latency: {latency_ms:.1f} ms",
        (x0, y0 + dy), _FONT, 0.55, _COLOR_YELLOW, 2, cv2.LINE_AA,
    )

    y_table = y0 + 3 * dy

    # -- Pose table --
    if poses:
        pose_map = {p.tag_id: p for p in poses}

        # Column headers
        headers = ["ID", "X", "Y", "Z", "Roll", "Pitch", "Yaw"]
        for i, h in enumerate(headers):
            cv2.putText(
                frame, h, (col_x[i], y_table),
                _FONT, 0.45, _COLOR_GREEN, 1, cv2.LINE_AA,
            )

        # Separator line
        sep_y = y_table + 4
        cv2.line(frame, (x0, sep_y), (col_x[-1] + 50, sep_y), _COLOR_GREEN, 1)

        # Data rows
        y_row = y_table + dy
        for det in detections:
            if det.tag_id not in pose_map:
                continue
            p = pose_map[det.tag_id]
            roll, pitch, yaw = rotation_matrix_to_euler(p.rotation_matrix)

            row_data = [
                f"{p.tag_id:2d}",
                f"{p.translation_m[0]:.2f}",
                f"{p.translation_m[1]:.2f}",
                f"{p.translation_m[2]:.2f}",
                f"{np.degrees(roll):.1f}",
                f"{np.degrees(pitch):.1f}",
                f"{np.degrees(yaw):.1f}",
            ]
            for i, val in enumerate(row_data):
                cv2.putText(
                    frame, val, (col_x[i], y_row),
                    _FONT, 0.45, _COLORS_COLUMN[i], 1, cv2.LINE_AA,
                )
            y_row += dy

        # Unit label below table
        cv2.putText(
            frame, "(m)", (col_x[1], y_row),
            _FONT, 0.35, _COLOR_CYAN, 1, cv2.LINE_AA,
        )
        cv2.putText(
            frame, "(deg)", (col_x[4], y_row),
            _FONT, 0.35, _COLOR_CYAN, 1, cv2.LINE_AA,
        )
    else:
        # No pose info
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
