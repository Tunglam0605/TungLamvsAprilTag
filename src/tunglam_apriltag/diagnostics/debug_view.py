"""Debug/final frame rendering for the OpenCV desktop app."""

from __future__ import annotations

# Diagnostics-only module.
import logging
from typing import TYPE_CHECKING

import cv2
import numpy as np

from tunglam_apriltag.diagnostics.overlay import draw_detections
from tunglam_apriltag.diagnostics.transforms import rotation_matrix_to_euler
from tunglam_apriltag.models import TagDetection, TagPose

if TYPE_CHECKING:
    from tunglam_apriltag.app import FrameResult, PipelineContext

LOGGER = logging.getLogger(__name__)


def render_frame(
    ctx: PipelineContext,
    frame_bgr: cv2.Mat,
    result: FrameResult,
) -> int | None:
    """Render overlay/debug view and show it through OpenCV."""
    if not ctx.config.display_enabled:
        return None

    if ctx.config.display_show_steps:
        display_frame = _make_stage_view(ctx, frame_bgr, result)
    else:
        display_frame = _make_final_view(ctx, frame_bgr, result)

    cv2.imshow("TungLamvsAprilTag", display_frame)

    key = cv2.waitKey(1) & 0xFF
    if key in (ord("q"), 27):
        LOGGER.info("User requested exit")
        return 0

    return None


def _make_final_view(
    ctx: PipelineContext,
    frame_bgr: cv2.Mat,
    result: FrameResult,
) -> cv2.Mat:
    """Create final view: detections, axes and HUD."""
    display_frame = frame_bgr.copy()
    draw_detections(
        display_frame,
        result.detections,
        result.fps,
        result.latency_ms,
        poses=result.poses,
        camera_matrix=ctx.calibration.camera_matrix if ctx.calibration is not None else None,
        dist_coeffs=ctx.calibration.dist_coeffs if ctx.calibration is not None else None,
        show_fps=ctx.config.display_show_fps,
        show_latency=ctx.config.display_show_latency,
    )
    return display_frame


def _make_stage_view(
    ctx: PipelineContext,
    frame_bgr: cv2.Mat,
    result: FrameResult,
) -> cv2.Mat:
    """Create 2x4 staged pipeline debug view."""
    raw_view = frame_bgr.copy()
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    gray_view = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

    detection_view = frame_bgr.copy()
    draw_detections(
        detection_view,
        result.detections,
        result.fps,
        result.latency_ms,
        poses=None,
        show_fps=False,
        show_latency=False,
        show_hud=False,
    )

    raw_pose_view = _make_pose_debug_view(
        frame_bgr,
        result.detections,
        result.raw_poses,
        "solvePnP",
    )
    ema_view = _make_pose_debug_view(frame_bgr, result.detections, result.poses, "EMA")
    tracking_view = _make_tracking_view(frame_bgr, result)
    axes_view = frame_bgr.copy()
    draw_detections(
        axes_view,
        result.detections,
        result.fps,
        result.latency_ms,
        poses=result.poses,
        camera_matrix=ctx.calibration.camera_matrix if ctx.calibration is not None else None,
        dist_coeffs=ctx.calibration.dist_coeffs if ctx.calibration is not None else None,
        show_fps=False,
        show_latency=False,
        show_hud=False,
        show_tag_info=False,
        show_axes=True,
    )
    final_view = _make_final_view(ctx, frame_bgr, result)

    panels = [
        _label_panel(raw_view, "1 Anh goc tu camera"),
        _label_panel(gray_view, "2 Anh xam cho detector"),
        _label_panel(detection_view, "3 Nhan dien AprilTag"),
        _label_panel(raw_pose_view, "4 solvePnP: x y z rpy"),
        _label_panel(ema_view, "5 Loc nhieu EMA"),
        _label_panel(tracking_view, "6 Trang thai tracking"),
        _label_panel(axes_view, "7 Ve truc XYZ"),
        _label_panel(final_view, "8 Ket qua cuoi + HUD"),
    ]
    row_1 = cv2.hconcat(panels[0:4])
    row_2 = cv2.hconcat(panels[4:8])
    return cv2.vconcat([row_1, row_2])


def _make_pose_debug_view(
    frame_bgr: cv2.Mat,
    detections: list[TagDetection],
    poses: list[TagPose | None],
    title: str,
) -> cv2.Mat:
    """Draw pose numbers onto a debug panel."""
    view = frame_bgr.copy()
    y = 54
    valid_count = sum(p is not None for p in poses)
    _draw_debug_line(view, f"{title}: {valid_count}/{len(detections)} pose", y)
    y += 24

    if not detections:
        _draw_debug_line(view, "Chua thay tag", y)
        return view

    rows = sorted(
        zip(detections, poses),
        key=lambda item: item[0].decision_margin,
        reverse=True,
    )
    max_rows = 4
    for det, pose in rows[:max_rows]:
        if pose is None:
            _draw_debug_line(view, f"ID {det.tag_id}: chua co pose", y)
            y += 22
            continue

        roll, pitch, yaw = rotation_matrix_to_euler(pose.rotation_matrix)
        x_m, y_m, z_m = pose.translation_m
        _draw_debug_line(
            view,
            f"ID {pose.tag_id}: x={x_m:.2f} y={y_m:.2f} z={z_m:.2f} m",
            y,
        )
        y += 22
        _draw_debug_line(
            view,
            "rpy="
            f"{np.degrees(roll):.1f} "
            f"{np.degrees(pitch):.1f} "
            f"{np.degrees(yaw):.1f} deg",
            y,
        )
        y += 26
        if y > view.shape[0] - 24:
            _draw_debug_line(view, "...", y)
            break

    remaining = max(0, len(rows) - max_rows)
    if remaining:
        _draw_debug_line(view, f"... con {remaining} tag khac", y)

    return view


def _make_tracking_view(frame_bgr: cv2.Mat, result: FrameResult) -> cv2.Mat:
    """Draw state-machine status onto a debug panel."""
    view = frame_bgr.copy()
    tracking = result.tracking
    lines = [
        f"State: {tracking.state}",
        f"Tags: {len(result.detections)}",
        f"Age: {tracking.age_s:.2f}s",
    ]
    if tracking.detection is not None:
        lines.append(f"Last ID: {tracking.detection.tag_id}")
    if tracking.pose is not None:
        x_m, y_m, z_m = tracking.pose.translation_m
        lines.append(f"Pose: x={x_m:.2f} y={y_m:.2f} z={z_m:.2f}")
    else:
        lines.append("Pose: None")

    y = 54
    for line in lines:
        _draw_debug_line(view, line, y)
        y += 26
    return view


def _draw_debug_line(frame: cv2.Mat, text: str, y: int) -> None:
    """Draw one readable debug line with a black outline."""
    cv2.putText(
        frame,
        text,
        (10, y),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (0, 0, 0),
        3,
        cv2.LINE_AA,
    )
    cv2.putText(
        frame,
        text,
        (10, y),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )


def _label_panel(frame: cv2.Mat, label: str) -> cv2.Mat:
    """Attach a step label to the top-left corner of a resized panel."""
    panel = cv2.resize(frame, (320, 240), interpolation=cv2.INTER_AREA)
    cv2.rectangle(panel, (0, 0), (320, 30), (0, 0, 0), -1)
    cv2.putText(
        panel,
        label,
        (8, 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.47,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )
    return panel

