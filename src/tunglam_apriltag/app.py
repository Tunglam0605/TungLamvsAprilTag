"""Application orchestration for Phase 3 — 2D Detection + Pose Estimation.

Camera → detector → pose estimation → overlay loop.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

import cv2

from tunglam_apriltag import __version__
from tunglam_apriltag.camera.opencv_camera import OpencvCamera
from tunglam_apriltag.config import load_config
from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.filtering.pose_filter import PoseFilter
from tunglam_apriltag.geometry.calibration import (
    IntrinsicProfile,
    is_calibration_valid,
    load_intrinsic,
    profile_for_resolution,
)
from tunglam_apriltag.geometry.pose_estimator import PoseEstimator
from tunglam_apriltag.models import FramePacket
from tunglam_apriltag.tracking.tag_tracker import TagTracker
from tunglam_apriltag.tracking.tf_manager import TfManager
from tunglam_apriltag.visualization.overlay import draw_detections

LOGGER = logging.getLogger(__name__)


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


# ---------------------------------------------------------------------------
# TF config loader
# ---------------------------------------------------------------------------


def _load_tf_config(path: str) -> dict[int, dict]:
    """Load tag transforms from a TOML file."""
    import tomli
    with open(path, "rb") as fh:
        raw: dict = tomli.load(fh)
    tags_raw = raw.get("tags", {})
    result: dict[int, dict] = {}
    for kid, v in tags_raw.items():
        try:
            tag_id = int(kid)
        except ValueError:
            continue
        result[tag_id] = {
            "x_m": float(v.get("x_m", 0)),
            "y_m": float(v.get("y_m", 0)),
            "z_m": float(v.get("z_m", 0)),
            "roll_deg": float(v.get("roll_deg", 0)),
            "pitch_deg": float(v.get("pitch_deg", 0)),
            "yaw_deg": float(v.get("yaw_deg", 0)),
        }
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="tunglam-apriltag",
        description="AprilTag detection and pose estimation pipeline.",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to TOML configuration file (default: config/default.toml)",
    )
    parser.add_argument(
        "--tf-config",
        type=str,
        default=None,
        help="Path to tag world-frame transform TOML (default: none)",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging verbosity (default: INFO)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"tunglam-apriltag {__version__}",
    )
    parser.add_argument(
        "--find-focal",
        action="store_true",
        help="Run interactive focal length finder (requires --tag-size-mm)",
    )
    return parser


def _capture_loop(config_path: str | None, tf_config_path: str | None = None) -> int:
    """Camera capture, detection and pose estimation loop."""
    config = load_config(config_path)

    camera = OpencvCamera(
        index=config.camera_index,
        width=config.camera_width,
        height=config.camera_height,
        fps=config.camera_fps,
    )
    detector = AprilTagDetector(
        family=config.apriltag_family,
        threads=config.apriltag_threads,
        quad_decimate=config.apriltag_quad_decimate,
        refine_edges=config.apriltag_refine_edges,
        minimum_decision_margin=config.apriltag_minimum_decision_margin,
    )

    # Load calibration profile (Phase 2)
    calibration: IntrinsicProfile | None = None
    if config.pose_calibration_path:
        try:
            calibration = load_intrinsic(config.pose_calibration_path)
            if is_calibration_valid(calibration):
                LOGGER.info(
                    "Calibration loaded: %dx%d, reproj=%.3f px",
                    calibration.width, calibration.height,
                    calibration.reprojection_error,
                )
            else:
                LOGGER.warning("Calibration file found but invalid — pose disabled")
                calibration = None
        except Exception as exc:
            LOGGER.warning("Failed to load calibration '%s': %s", config.pose_calibration_path, exc)
    else:
        calibration = profile_for_resolution(config.camera_width, config.camera_height)

    # Initialise pose estimator if calibration is valid and pose enabled (Phase 3)
    pose_estimator: PoseEstimator | None = None
    if not config.pose_enabled:
        LOGGER.info("Pose estimation disabled by config (pose.enabled = false)")
    elif calibration is not None and is_calibration_valid(calibration):
        pose_estimator = PoseEstimator(calibration=calibration, tag_size_m=config.pose_tag_size_m)
        LOGGER.info("Pose estimation ready (tag size: %.3f m)", config.pose_tag_size_m)
    else:
        LOGGER.info("Pose estimation disabled (no valid calibration)")

    # TF manager — world-frame transforms per tag ID
    tf_manager = TfManager()
    if tf_config_path:
        try:
            tag_tfs = _load_tf_config(tf_config_path)
            for tid, info in tag_tfs.items():
                tf_manager.register_tag(
                    tid,
                    x_m=info["x_m"],
                    y_m=info["y_m"],
                    z_m=info["z_m"],
                    roll_deg=info["roll_deg"],
                    pitch_deg=info["pitch_deg"],
                    yaw_deg=info["yaw_deg"],
                )
            LOGGER.info("Loaded %d tag transforms from %s", len(tag_tfs), tf_config_path)
        except Exception as exc:
            LOGGER.warning("Failed to load TF config '%s': %s", tf_config_path, exc)

    # Tracking and filtering (Phase 4)
    tracker = TagTracker(
        lost_timeout_s=config.tracking_lost_timeout_s,
        maximum_pose_jump_m=config.tracking_maximum_pose_jump_m,
    )
    pose_filter = PoseFilter(alpha=0.5)

    # Timing state for FPS / latency
    _fps_counter = _FpsCounter()
    window_name = "TungLamvsAprilTag"

    LOGGER.info("Starting capture loop — press 'q' or 'Esc' to exit")

    with camera:
        if config.display_enabled:
            cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)

        for frame_bgr, captured_at_s in camera:
            # ------------------------------------------------------------------
            # Detect
            # ------------------------------------------------------------------
            packet = FramePacket(
                frame_bgr=frame_bgr,
                captured_at_s=captured_at_s,
                sequence=_fps_counter.frame_count + 1,
            )

            detections = detector.detect(packet)

            # ------------------------------------------------------------------
            # Pose estimation (Phase 3)
            # ------------------------------------------------------------------
            raw_poses = []
            if pose_estimator is not None:
                for det in detections:
                    pose = pose_estimator.estimate(det)
                    if pose is not None:
                        # Apply EMA filter (Phase 4)
                        filtered = pose_filter.filter(pose)
                        raw_poses.append(filtered)

            # ------------------------------------------------------------------
            # Tracking state machine (Phase 4)
            # ------------------------------------------------------------------
            now = time.monotonic()
            tracker.update(detections, raw_poses, now=now)

            log_pose_debug = LOGGER.isEnabledFor(logging.DEBUG)
            if raw_poses and log_pose_debug:
                for p in raw_poses:
                    LOGGER.debug(
                        "Pose id=%d t=(%.3f, %.3f, %.3f) z=%.3f m",
                        p.tag_id,
                        p.translation_m[0],
                        p.translation_m[1],
                        p.translation_m[2],
                            p.translation_m[2],
                        )

            # ------------------------------------------------------------------
            # Measure
            # ------------------------------------------------------------------
            now = time.monotonic()
            latency_s = now - captured_at_s
            _fps_counter.tick(now)
            fps = _fps_counter.fps
            latency_ms = latency_s * 1000.0

            LOGGER.debug(
                "Frame %d: %d detection(s), %d pose(s), FPS=%.1f, latency=%.1f ms",
                packet.sequence,
                len(detections),
                len(raw_poses),
                fps,
                latency_ms,
            )

            # ------------------------------------------------------------------
            # Display
            # ------------------------------------------------------------------
            if config.display_enabled:
                display_frame = frame_bgr.copy()
                draw_detections(
                    display_frame,
                    detections,
                    fps,
                    latency_ms,
                    poses=raw_poses,
                    camera_matrix=calibration.camera_matrix if calibration is not None else None,
                    dist_coeffs=calibration.dist_coeffs if calibration is not None else None,
                )
                cv2.imshow(window_name, display_frame)

                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):  # 'q' or Esc
                    LOGGER.info("User requested exit")
                    break

    if config.display_enabled:
        cv2.destroyWindow(window_name)
    LOGGER.info("Capture loop ended (processed %d frames)", _fps_counter.frame_count)

    return 0


# ---------------------------------------------------------------------------
# Simple FPS counter
# ---------------------------------------------------------------------------


class _FpsCounter:
    """Sliding-window FPS counter using a 1-second rolling window."""

    def __init__(self) -> None:
        self.frame_count: int = 0
        self.fps: float = 0.0
        self._window_start: float = 0.0
        self._window_frames: int = 0

    def tick(self, now: float) -> None:
        self.frame_count += 1
        self._window_frames += 1

        elapsed = now - self._window_start
        if elapsed >= 1.0:
            self.fps = self._window_frames / elapsed
            self._window_start = now
            self._window_frames = 0


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def run(config_path: str | None, log_level: str, tf_config_path: str | None = None) -> int:
    """Run the application pipeline."""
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
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args()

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

    sys.exit(run(args.config, args.log_level, tf_config_path=args.tf_config))
