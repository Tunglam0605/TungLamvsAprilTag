"""app.py — File chính của ứng dụng, điều phối toàn bộ pipeline.

Việc phối hợp tất cả module:
    Camera → Detector → Pose Estimator → Tracker → Overlay → Hiển thị

Cách chạy:
    python -m tunglam_apriltag --config config/config.local.toml

Các hàm chính trong file này (đã tách nhỏ để dễ test và mở rộng):
    1. build_pipeline(config, tf_config_path) — Tạo toàn bộ pipeline
    2. load_calibration(config) — Chỉ load calibration
    3. process_frame(...) — Detect + pose + filter
    4. render_frame(...) — Vẽ overlay + hiển thị
    5. _capture_loop() — Vòng lặp chính (gọi 4 hàm trên)

Ý nghĩa từng thư viện:
    argparse: Đọc tham số dòng lệnh (--config, --log-level, --version)
    logging: Ghi log thay vì print()
    time: Đo thời gian thực (latency, FPS) — dùng monotonic()
    cv2 (OpenCV): Thư viện thị giác máy tính — camera, xử lý ảnh, hiển thị
"""

from __future__ import annotations

import argparse  # Xử lý tham số dòng lệnh
import logging  # Ghi log
import sys  # Thoát chương trình (sys.exit)
import time  # Đo thời gian monotonic
from dataclasses import dataclass  # Tạo class chứa pipeline (không frozen để dễ dùng)

import cv2  # OpenCV — camera, xử lý ảnh, hiển thị
import numpy as np

from tunglam_apriltag import __version__  # Lấy version từ __init__.py
from tunglam_apriltag.camera.opencv_camera import OpencvCamera  # Camera adapter
from tunglam_apriltag.config import AppConfig, load_config  # Load cấu hình TOML
from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector  # Detector
from tunglam_apriltag.filtering.pose_filter_bank import PoseFilterBank  # Lọc pose theo từng tag
from tunglam_apriltag.geometry.calibration import (  # Calibration camera
    IntrinsicProfile,  # Kiểu dữ liệu intrinsic
    is_calibration_valid,  # Kiểm tra intrinsic hợp lệ
    load_intrinsic,  # Đọc file calibration
    profile_for_resolution,  # Tự động tìm profile theo resolution
)
from tunglam_apriltag.geometry.pose_estimator import PoseEstimator  # Tính pose 3D
from tunglam_apriltag.geometry.transforms import rotation_matrix_to_euler
from tunglam_apriltag.models import (
    FramePacket,
    TagDetection,
    TagObservation,
    TagPose,
    TrackingResult,
)  # Gói tin frame
from tunglam_apriltag.tracking.tag_tracker import TagTracker  # State machine
from tunglam_apriltag.tracking.tf_manager import TfManager  # Quản lý TF
from tunglam_apriltag.visualization.debug_view import render_frame as render_debug_frame
from tunglam_apriltag.visualization.overlay import draw_detections  # Vẽ overlay

# Logger riêng cho module này
LOGGER = logging.getLogger(__name__)


# =====================================================================
#  PIPELINE CONTAINER — Một class chứa toàn bộ pipeline state
# =====================================================================
# Lý do: Thay vì truyền 7-8 biến rời rạc giữa các hàm, ta gom vào một
# class duy nhất. Dễ quản lý, dễ mở rộng (thêm module = thêm 1 field).
# =====================================================================


@dataclass
class PipelineContext:
    """PipelineContext — Chứa toàn bộ trạng thái pipeline.

    Tất cả các module được khởi tạo ở đầu và lưu vào đây.
    process_frame() và render_frame() đọc từ context này.

    Các trường:
        config: AppConfig — cấu hình từ TOML
        camera: OpencvCamera — camera đang dùng
        detector: AprilTagDetector — phát hiện tag
        calibration: IntrinsicProfile | None — intrinsic camera
        pose_estimator: PoseEstimator | None — tính pose 3D
    pose_filter_bank: PoseFilterBank — mỗi tag/detection có EMA filter riêng
        tracker: TagTracker — state machine
        tf_manager: TfManager — world-frame TF
        fps_counter: _FpsCounter — đếm FPS
    """
    config: AppConfig
    camera: OpencvCamera
    detector: AprilTagDetector
    calibration: IntrinsicProfile | None
    pose_estimator: PoseEstimator | None
    pose_filter_bank: PoseFilterBank
    tracker: TagTracker
    tf_manager: TfManager
    fps_counter: _FpsCounter
    console_last_ids: tuple[int, ...] | None = None


@dataclass
class FrameResult:
    """FrameResult — dữ liệu trung gian của một frame để hiển thị/tách bước debug.

    raw_poses: pose thô từ solvePnP, chưa qua EMA.
    poses: pose đã lọc EMA, dùng cho tracking và overlay cuối.
    tracking: trạng thái SEARCHING / TRACKING / LOST sau khi cập nhật frame.
    """
    observations: list[TagObservation]
    tracking: TrackingResult
    fps: float
    latency_ms: float

    @property
    def detections(self) -> list[TagDetection]:
        """Detection list view, aligned with observations."""
        return [obs.detection for obs in self.observations]

    @property
    def raw_poses(self) -> list[TagPose | None]:
        """Raw pose list view, aligned with detections."""
        return [obs.raw_pose for obs in self.observations]

    @property
    def poses(self) -> list[TagPose | None]:
        """Filtered pose list view, aligned with detections."""
        return [obs.pose for obs in self.observations]


# =====================================================================
#  1. BUILD PIPELINE — Khởi tạo toàn bộ pipeline từ config
# =====================================================================


def build_pipeline(config_path: str | None,
                   tf_config_path: str | None = None) -> PipelineContext:
    """build_pipeline — Tạo toàn bộ pipeline từ file cấu hình.

    Hàm này làm tất cả công việc khởi tạo: load config, mở camera,
    tạo detector, load calibration, tạo pose estimator, tracker, TF, filter.

    Parameters
    ----------
    config_path: str | None — Đường dẫn file TOML (None = default)
    tf_config_path: str | None — Đường dẫn file TF (None = không dùng)

    Returns
    -------
    PipelineContext — Chứa tất cả module đã sẵn sàng

    Raises
    ------
    FileNotFoundError — Không tìm thấy file config
    RuntimeError — Không mở được camera
    """
    # --- Bước 1: Load cấu hình ---
    config = load_config(config_path)

    # --- Bước 2: Mở camera ---
    camera = OpencvCamera(
        index=config.camera_index,
        source=config.camera_source,
        width=config.camera_width,
        height=config.camera_height,
        fps=config.camera_fps,
    )

    # --- Bước 3: Tạo detector ---
    detector = AprilTagDetector(
        family=config.apriltag_family,
        threads=config.apriltag_threads,
        quad_decimate=config.apriltag_quad_decimate,
        refine_edges=config.apriltag_refine_edges,
        minimum_decision_margin=config.apriltag_minimum_decision_margin,
    )

    # --- Bước 4: Pose được cấu hình sau khi camera open() và biết resolution thực tế ---
    calibration: IntrinsicProfile | None = None
    pose_estimator: PoseEstimator | None = None

    # --- Bước 5: Load TF ---
    tf_manager = TfManager()
    if tf_config_path:
        _load_tf_config_into(tf_manager, tf_config_path)

    # --- Bước 6: Tạo tracker và filter ---
    tracker = TagTracker(
        lost_timeout_s=config.tracking_lost_timeout_s,
        maximum_pose_jump_m=config.tracking_maximum_pose_jump_m,
    )
    pose_filter_bank = PoseFilterBank(alpha=0.5)

    # --- Bước 7: FPS counter ---
    fps_counter = _FpsCounter()

    return PipelineContext(
        config=config,
        camera=camera,
        detector=detector,
        calibration=calibration,
        pose_estimator=pose_estimator,
        pose_filter_bank=pose_filter_bank,
        tracker=tracker,
        tf_manager=tf_manager,
        fps_counter=fps_counter,
    )


# =====================================================================
#  2. LOAD CALIBRATION — Xử lý riêng việc load intrinsic camera
# =====================================================================


def _load_calibration(
    config: AppConfig,
    frame_width: int,
    frame_height: int,
) -> IntrinsicProfile | None:
    """_load_calibration — Load intrinsic camera từ config.

    Thứ tự ưu tiên:
    1. Nếu có calibration_path → đọc file đó
    2. Nếu không → tự động tìm trong thư mục calibration/ theo resolution

    Parameters
    ----------
    config: AppConfig — cấu hình

    Returns
    -------
    IntrinsicProfile | None — None nếu không tìm thấy hoặc không hợp lệ
    """
    if config.pose_calibration_path:
        try:
            profile = load_intrinsic(config.pose_calibration_path)
            if profile.width != frame_width or profile.height != frame_height:
                LOGGER.warning(
                    "Calibration resolution %dx%d does not match camera %dx%d; pose disabled",
                    profile.width,
                    profile.height,
                    frame_width,
                    frame_height,
                )
                return None
            if is_calibration_valid(profile):
                LOGGER.info(
                    "Calibration loaded: %dx%d, reproj=%.3f px",
                    profile.width, profile.height, profile.reprojection_error,
                )
                return profile
            LOGGER.warning("Calibration file found but invalid — pose disabled")
            return None
        except Exception as exc:
            LOGGER.warning(
                "Failed to load calibration '%s': %s",
                config.pose_calibration_path, exc,
            )
            return None

    # Tự động tìm theo resolution
    profile = profile_for_resolution(frame_width, frame_height)
    if profile is not None:
        LOGGER.info("Auto-detected calibration: %dx%d", profile.width, profile.height)
    return profile


def _configure_pose_estimation(ctx: PipelineContext) -> None:
    """Configure calibration and pose estimator after the camera reports real resolution."""
    if not ctx.config.pose_enabled:
        LOGGER.info("Pose estimation disabled by config (pose.enabled = false)")
        return

    resolution = ctx.camera.actual_resolution
    if resolution is None:
        LOGGER.warning("Camera actual resolution is unknown; pose disabled")
        return

    frame_width, frame_height = resolution
    calibration = _load_calibration(ctx.config, frame_width, frame_height)
    ctx.calibration = calibration

    if calibration is not None and is_calibration_valid(calibration):
        ctx.pose_estimator = PoseEstimator(
            calibration=calibration,
            tag_size_m=ctx.config.pose_tag_size_m,
        )
        LOGGER.info(
            "Pose estimation ready for %dx%d (tag size: %.3f m)",
            frame_width,
            frame_height,
            ctx.config.pose_tag_size_m,
        )
    else:
        LOGGER.info("Pose estimation disabled (no valid calibration for actual resolution)")


# =====================================================================
#  3. PROCESS FRAME — Detect + pose + filter (xử lý 1 frame)
# =====================================================================


def process_frame(
    ctx: PipelineContext,
    frame_bgr: cv2.Mat,
    captured_at_s: float,
) -> FrameResult:
    """process_frame — Xử lý một frame qua pipeline.

    Quy trình:
        1. FramePacket → AprilTagDetector.detect() → list[TagDetection]
        2. PoseEstimator.estimate() → TagPose cho mỗi detection
        3. PoseFilter.filter() → làm mượt pose
        4. TagTracker.update() → cập nhật state machine
        5. Tính FPS + latency

    Parameters
    ----------
    ctx: PipelineContext — pipeline state
    frame_bgr: cv2.Mat — ảnh BGR từ camera
    captured_at_s: float — timestamp lúc chụp
    fps_counter: _FpsCounter — bộ đếm FPS

    Returns
    -------
    FrameResult:
        detections: list[TagDetection]
        raw_poses: list[TagPose | None], pose thô từ solvePnP
        poses: list[TagPose | None], cùng thứ tự với detections
        tracking: TrackingResult
        fps: float
        latency_ms: float
    """
    # 3a: Tạo FramePacket và detect
    fsc = ctx.fps_counter
    packet = FramePacket(
        frame_bgr=frame_bgr,
        captured_at_s=captured_at_s,
        sequence=fsc.frame_count + 1,
    )
    detections = sorted(ctx.detector.detect(packet), key=_detection_sort_key)

    # 3b: Pose estimation + filter + world-frame TF
    observations: list[TagObservation] = []
    if ctx.pose_estimator is not None:
        occurrence_by_tag: dict[int, int] = {}
        active_filter_keys: set[tuple[int, int]] = set()
        for det in detections:
            occurrence = occurrence_by_tag.get(det.tag_id, 0)
            occurrence_by_tag[det.tag_id] = occurrence + 1

            pose = ctx.pose_estimator.estimate(det)
            raw_pose = pose
            if pose is not None:
                # Không dùng chung một EMA filter cho mọi tag.
                # Nếu dùng chung, pose của tag trước sẽ kéo lệch trục XYZ của tag sau.
                key = (det.tag_id, occurrence)
                active_filter_keys.add(key)
                filtered = ctx.pose_filter_bank.filter(key, pose)
                # Tính world-frame camera (nếu có TF)
                t_world = ctx.tf_manager.compute_camera_in_world(filtered)
                if t_world is not None:
                    LOGGER.debug(
                        "Cam in world: x=%.2f y=%.2f z=%.2f",
                        t_world[0, 3], t_world[1, 3], t_world[2, 3],
                    )
                pose = filtered
            observations.append(TagObservation(detection=det, raw_pose=raw_pose, pose=pose))
        ctx.pose_filter_bank.prune_except(active_filter_keys)
    else:
        observations = [
            TagObservation(detection=det, raw_pose=None, pose=None)
            for det in detections
        ]

    # 3c: Tracking state machine
    now = time.monotonic()
    valid_poses = [obs.pose for obs in observations if obs.pose is not None]
    tracking = ctx.tracker.update(detections, valid_poses, now=now)

    # 3d: Đo hiệu năng
    now = time.monotonic()
    latency_s = now - captured_at_s
    fsc.tick(now)
    fps = fsc.fps
    latency_ms = latency_s * 1000.0

    if ctx.config.console_report_ids:
        detected_ids = tuple(det.tag_id for det in detections)
        if detected_ids != ctx.console_last_ids:
            ids_text = ", ".join(str(tag_id) for tag_id in detected_ids) or "none"
            LOGGER.info("AprilTag IDs: %s | FPS %.1f", ids_text, fps)
            ctx.console_last_ids = detected_ids

    LOGGER.debug(
        "Frame %d: %d detection(s), %d pose(s), FPS=%.1f, latency=%.1f ms",
        packet.sequence, len(detections), len(observations), fps, latency_ms,
    )

    return FrameResult(
        observations=observations,
        tracking=tracking,
        fps=fps,
        latency_ms=latency_ms,
    )


def _detection_sort_key(det: TagDetection) -> tuple[int, float, float]:
    """Sắp xếp ổn định để ghép pose/filter đúng khi có nhiều bản in cùng tag_id."""
    return (det.tag_id, float(det.center_px[1]), float(det.center_px[0]))


# =====================================================================
#  4. RENDER FRAME — Vẽ overlay và hiển thị
# =====================================================================


def render_frame(
    ctx: PipelineContext,
    frame_bgr: cv2.Mat,
    result: FrameResult,
) -> int | None:
    """render_frame — Vẽ overlay lên frame và hiển thị qua OpenCV.

    Parameters
    ----------
    ctx: PipelineContext
    frame_bgr: cv2.Mat — ảnh gốc
    result: FrameResult — dữ liệu đã xử lý của frame

    Returns
    -------
    int | None:
        None — tiếp tục vòng lặp
        0 — người dùng yêu cầu thoát (q/Esc)
    """
    if not ctx.config.display_enabled:
        return None

    if ctx.config.display_show_steps:
        display_frame = _make_stage_view(ctx, frame_bgr, result)
    else:
        display_frame = _make_final_view(ctx, frame_bgr, result)

    cv2.imshow("TungLamvsAprilTag", display_frame)

    # Bắt sự kiện bàn phím
    key = cv2.waitKey(1) & 0xFF
    if key in (ord("q"), 27):  # q hoặc Esc
        LOGGER.info("User requested exit")
        return 0

    return None


def _make_final_view(
    ctx: PipelineContext,
    frame_bgr: cv2.Mat,
    result: FrameResult,
) -> cv2.Mat:
    """Tạo khung cuối: detection + trục XYZ + HUD."""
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
        show_decision_margin=ctx.config.display_show_decision_margin,
    )
    return display_frame


def _make_stage_view(
    ctx: PipelineContext,
    frame_bgr: cv2.Mat,
    result: FrameResult,
) -> cv2.Mat:
    """Tạo khung 2x4 để xem pipeline xử lý từng bước.

    1 Ảnh gốc từ camera.
    2 Ảnh xám đưa vào AprilTag detector.
    3 Kết quả detect: 4 góc tag + ID.
    4 Pose thô từ solvePnP.
    5 Pose sau lọc EMA.
    6 State machine SEARCHING/TRACKING/LOST.
    7 Trục XYZ.
    8 Kết quả cuối có HUD.
    """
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
    """Vẽ số pose lên một panel debug.

    Dùng cho cả bước solvePnP thô và bước pose sau lọc EMA. Pose được ghép theo
    thứ tự detection nên vẫn đúng khi có nhiều bản in cùng tag_id.
    """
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
    """Vẽ trạng thái state machine lên panel debug."""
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
    """Vẽ một dòng debug có nền đen để dễ đọc trên ảnh camera."""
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
    """Gắn nhãn bước xử lý lên góc trái mỗi panel."""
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


# =====================================================================
#  5. CAPTURE LOOP — Vòng lặp chính (gói gọn, dễ đọc)
# =====================================================================


def _capture_loop(config_path: str | None,
                  tf_config_path: str | None = None) -> int:
    """_capture_loop — Vòng lặp chụp ảnh, detect, tính pose, hiển thị.

    Sau khi tách nhỏ, vòng lặp chính rất ngắn gọn:
        1. build_pipeline() — tạo pipeline
        2. Mở camera (context manager)
        3. for...in camera: process_frame() + render_frame()
        4. Dọn dẹp

    Returns
    -------
    int — 0 = thành công
    """
    # Bước 1-7: Build toàn bộ pipeline
    ctx = build_pipeline(config_path, tf_config_path)

    LOGGER.info("Starting capture loop — press 'q' or 'Esc' to exit")

    # Mở camera bằng context manager (tự động open/release)
    with ctx.camera:
        _configure_pose_estimation(ctx)

        if ctx.config.display_enabled:
            cv2.namedWindow("TungLamvsAprilTag", cv2.WINDOW_NORMAL)

        for frame_bgr, captured_at_s in ctx.camera:
            # Process: detect → pose → filter → track
            result = process_frame(ctx, frame_bgr, captured_at_s)

            # Render: vẽ overlay + hiển thị
            exit_code = render_debug_frame(ctx, frame_bgr, result)
            if exit_code is not None:
                break

    # Dọn dẹp
    if ctx.config.display_enabled:
        cv2.destroyWindow("TungLamvsAprilTag")
    LOGGER.info("Capture loop ended (processed %d frames)", ctx.fps_counter.frame_count)

    return 0


# =====================================================================
#  FPS COUNTER — Bộ đếm FPS
# =====================================================================


class _FpsCounter:
    """Đếm số frame xử lý được trong 1 giây trượt (sliding window)."""

    def __init__(self, now: float | None = None) -> None:
        self.frame_count: int = 0
        self.fps: float = 0.0
        self._window_frames: int = 0
        if now is None:
            import time
            now = time.monotonic()
        self._window_start: float = now

    def tick(self, now: float) -> None:
        """Cập nhật bộ đếm. Gọi mỗi khi xử lý xong một frame."""
        self.frame_count += 1
        self._window_frames += 1

        elapsed = now - self._window_start
        if elapsed >= 1.0:
            self.fps = self._window_frames / elapsed
            self._window_start = now
            self._window_frames = 0


# =====================================================================
#  TF CONFIG LOADER — Hỗ trợ load TF từ TOML
# =====================================================================


def _load_tf_config_into(tf_manager: TfManager, path: str) -> None:
    """_load_tf_config_into — Đọc file TOML và nạp vào TfManager.

    Parameters
    ----------
    tf_manager: TfManager — đối tượng cần nạp
    path: str — đường dẫn file TOML
    """
    from tunglam_apriltag.compat.toml import load as load_toml

    try:
        with open(path, "rb") as fh:
            raw: dict = load_toml(fh)
    except Exception as exc:
        LOGGER.warning("Failed to load TF config '%s': %s", path, exc)
        return

    tags_raw = raw.get("tags", {})
    count = 0
    for kid, v in tags_raw.items():
        try:
            tag_id = int(kid)
        except ValueError:
            continue
        tf_manager.register_tag(
            tag_id,
            x_m=float(v.get("x_m", 0)),
            y_m=float(v.get("y_m", 0)),
            z_m=float(v.get("z_m", 0)),
            roll_deg=float(v.get("roll_deg", 0)),
            pitch_deg=float(v.get("pitch_deg", 0)),
            yaw_deg=float(v.get("yaw_deg", 0)),
        )
        count += 1

    LOGGER.info("Loaded %d tag transforms from %s", count, path)


# =====================================================================
#  LOGGING SETUP
# =====================================================================


def _setup_logging(level: str) -> None:
    """Thiết lập hệ thống ghi log."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


# =====================================================================
#  CLI PARSER
# =====================================================================


def build_parser() -> argparse.ArgumentParser:
    """build_parser — Tạo parser cho tham số dòng lệnh.

    Returns
    -------
    argparse.ArgumentParser
    """
    parser = argparse.ArgumentParser(
        prog="tunglam-apriltag",
        description="AprilTag detection and pose estimation pipeline.",
    )
    parser.add_argument(
        "--config", type=str, default=None,
        help="Path to TOML configuration file (default: config/default.toml)",
    )
    parser.add_argument(
        "--tf-config", type=str, default=None,
        help="Path to tag world-frame transform TOML (default: none)",
    )
    parser.add_argument(
        "--log-level", type=str, default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging verbosity (default: INFO)",
    )
    parser.add_argument(
        "--version", action="version",
        version=f"tunglam-apriltag {__version__}",
    )
    parser.add_argument(
        "--find-focal", action="store_true",
        help="Run interactive focal length finder",
    )
    return parser


# =====================================================================
#  PUBLIC ENTRY POINTS
# =====================================================================


def run(config_path: str | None,
        log_level: str,
        tf_config_path: str | None = None) -> int:
    """run — Chạy ứng dụng.

    Được gọi từ __main__.py hoặc từ CLI (tunglam-apriltag).

    Parameters
    ----------
    config_path: str — Đường dẫn file config
    log_level: str — Mức log
    tf_config_path: str — Đường dẫn file TF (None = không)

    Returns
    -------
    int — 0 = thành công, 1 = lỗi
    """
    _setup_logging(log_level)
    LOGGER.info("TungLamvsAprilTag v%s starting", __version__)

    try:
        return _capture_loop(config_path, tf_config_path=tf_config_path)
    except FileNotFoundError as exc:
        LOGGER.error("Config not found: %s", exc)
        return 1
    except Exception:
        LOGGER.exception("Unhandled error in capture loop")
        return 1


def main() -> None:
    """main — Entry point từ dòng lệnh."""
    parser = build_parser()
    args = parser.parse_args()

    # Nếu dùng --find-focal, chạy tool thay vì pipeline chính
    if args.find_focal:
        _setup_logging(args.log_level)
        from tunglam_apriltag.calibration.find_focal import (
            _build_parser as ff_parser,
        )
        from tunglam_apriltag.calibration.find_focal import (
            run_focal_finder,
        )
        tag_size = input("Nhap kich thuoc tag (mm): ")
        ff_args = ff_parser().parse_args([
            "--config", args.config or "",
            "--tag-size-mm", tag_size,
        ])
        sys.exit(run_focal_finder(ff_args))

    # Chạy pipeline chính
    sys.exit(run(args.config, args.log_level, tf_config_path=args.tf_config))
