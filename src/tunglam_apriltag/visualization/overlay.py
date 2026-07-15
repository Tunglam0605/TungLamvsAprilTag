"""Visualization and debug overlay.

Draws detection results (tag ID, corners, center), pose axes, FPS,
and latency on the frame.  Designed to be lightweight — no GUI framework
calls beyond OpenCV ``putText`` / ``circle`` / ``polylines`` / ``line``.
"""

from __future__ import annotations

import logging

import cv2
import numpy as np

from tunglam_apriltag.models import TagDetection, TagPose

LOGGER = logging.getLogger(__name__)

# -- Colour constants (BGR) ----------------------------------------------------
_COLOR_GREEN = (0, 255, 0)
_COLOR_RED = (0, 0, 255)
_COLOR_BLUE = (255, 0, 0)
_COLOR_WHITE = (255, 255, 255)
_COLOR_YELLOW = (0, 255, 255)
_FONT = cv2.FONT_HERSHEY_SIMPLEX

_AXIS_LENGTH_PX = 50  # length of pose axes in pixels


def draw_detections(
    frame: np.ndarray,
    detections: list[TagDetection],
    fps: float,
    latency_ms: float,
    poses: list[TagPose] | None = None,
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
    """
    pose_map: dict[int, TagPose] = {}
    if poses:
        pose_map = {p.tag_id: p for p in poses}

    for det in detections:
        _draw_tag_outline(frame, det)
        _draw_tag_center(frame, det)
        _draw_tag_label(frame, det)

        pose = pose_map.get(det.tag_id)
        if pose is not None:
            _draw_pose_axes(frame, det, pose)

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


def _draw_pose_axes(frame: np.ndarray, det: TagDetection, pose: TagPose) -> None:
    """Draw 3D coordinate axes on the tag centre using the estimated pose.

    Axis colours (BGR): X=blue, Y=green, Z=red.
    """
    tag_pts = np.array(
        [
            [0.0, 0.0, 0.0],
            [pose.translation_m[2] * 0.5, 0.0, 0.0],  # X
            [0.0, pose.translation_m[2] * 0.5, 0.0],  # Y
            [0.0, 0.0, pose.translation_m[2] * 0.5],  # Z
        ],
        dtype=np.float64,
    )

    # Project 3D points to 2D image plane
    img_pts, _ = cv2.projectPoints(
        tag_pts,
        cv2.Rodrigues(pose.rotation_matrix)[0],
        pose.translation_m,
        np.eye(3),  # Will use the detection's camera matrix via calibration
        np.zeros((1, 5)),
    )
    img_pts = img_pts.squeeze().astype(np.int32)

    cx, cy = int(det.center_px[0]), int(det.center_px[1])

    # Draw the axes if projection is valid
    if len(img_pts) >= 4:
        axes = [(img_pts[1], _COLOR_BLUE), (img_pts[2], _COLOR_GREEN), (img_pts[3], _COLOR_RED)]
        for pt, color in axes:
            cv2.arrowedLine(frame, (cx, cy), (pt[0], pt[1]), color, 2, cv2.LINE_AA, tipLength=0.2)

    # Show translation info
    t = pose.translation_m
    info = f"x={t[0]:.2f} y={t[1]:.2f} z={t[2]:.2f} m"
    y_offset = int(np.max(det.corners_px[:, 1])) + 18
    cv2.putText(frame, info, (cx - 40, y_offset), _FONT, 0.4, _COLOR_YELLOW, 1, cv2.LINE_AA)


def _draw_hud(frame: np.ndarray, fps: float, latency_ms: float) -> None:
    """Draw FPS and latency HUD in the top-left corner."""
    lines = [
        f"FPS: {fps:.1f}",
        f"Latency: {latency_ms:.1f} ms",
    ]
    for i, line in enumerate(lines):
        y = 24 + i * 22
        cv2.putText(frame, line, (8, y), _FONT, 0.55, _COLOR_YELLOW, 2, cv2.LINE_AA)
