"""Visualization and debug overlay.

Draws detection results (tag ID, corners, center), FPS, and latency
on the frame.  Designed to be lightweight — no GUI framework calls
beyond OpenCV ``putText`` / ``circle`` / ``polylines``.
"""

from __future__ import annotations

import logging

import cv2
import numpy as np

from tunglam_apriltag.models import TagDetection

LOGGER = logging.getLogger(__name__)

# -- Colour constants (BGR) ----------------------------------------------------
_COLOR_GREEN = (0, 255, 0)
_COLOR_RED = (0, 0, 255)
_COLOR_WHITE = (255, 255, 255)
_COLOR_YELLOW = (0, 255, 255)
_FONT = cv2.FONT_HERSHEY_SIMPLEX


def draw_detections(
    frame: np.ndarray,
    detections: list[TagDetection],
    fps: float,
    latency_ms: float,
) -> None:
    """Draw detection overlays on the frame (in-place).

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
    """
    for det in detections:
        _draw_tag_outline(frame, det)
        _draw_tag_center(frame, det)
        _draw_tag_label(frame, det)

    _draw_hud(frame, fps, latency_ms)


def _draw_tag_outline(frame: np.ndarray, det: TagDetection) -> None:
    """Draw the tag quadrilateral and corner indices."""
    pts = det.corners_px.reshape((-1, 1, 2)).astype(np.int32)
    cv2.polylines(frame, [pts], isClosed=True, color=_COLOR_GREEN, thickness=2)

    # Mark each corner with a small circle and its index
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


def _draw_hud(frame: np.ndarray, fps: float, latency_ms: float) -> None:
    """Draw FPS and latency HUD in the top-left corner."""
    lines = [
        f"FPS: {fps:.1f}",
        f"Latency: {latency_ms:.1f} ms",
    ]
    for i, line in enumerate(lines):
        y = 24 + i * 22
        cv2.putText(frame, line, (8, y), _FONT, 0.55, _COLOR_YELLOW, 2, cv2.LINE_AA)
