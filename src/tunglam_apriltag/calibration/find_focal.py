"""Focal length finder — estimate camera intrinsics from a known tag.

Usage::

    python -m tunglam_apriltag --config config.local.toml --find-focal

Steps:
1. In tag, đo cạnh tag (mm).
2. Đặt tag cách camera ĐÚNG 1 mét (dùng thước).
3. Đưa tag vào camera, tool tự tính fx, fy, cx, cy.
4. Lưu ra file calibration.
"""

from __future__ import annotations

import argparse
import logging
import pathlib
import sys

import cv2
import numpy as np
from pupil_apriltags import Detector

from tunglam_apriltag.camera.factory import make_camera_source
from tunglam_apriltag.config import load_config

LOGGER = logging.getLogger(__name__)
_WIN = "Focal Finder"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Focal length finder from known tag.")
    p.add_argument(
        "--tag-size-mm",
        type=float,
        required=True,
        help="Measured tag side length in millimetres (e.g. 50 for 5cm tag).",
    )
    p.add_argument(
        "--output",
        type=str,
        default="calibration/my_camera.toml",
        help="Output calibration TOML path.",
    )
    p.add_argument(
        "--config",
        type=str,
        default=None,
        help="Camera config TOML.",
    )
    p.add_argument(
        "--distance-m",
        type=float,
        default=1.0,
        help="Tag-to-camera distance in metres (default: 1.0).",
    )
    return p


def _calculate_focal_length(
    tag_size_m: float,
    distance_m: float,
    tag_pixel_width: float,
    image_width: int,
    image_height: int,
) -> tuple[float, float, float, float]:
    """Calculate camera intrinsics from known tag size & distance.

    Uses the pinhole camera model:
        focal_length_px = (tag_pixel_width * distance_m) / tag_size_m

    Parameters
    ----------
    tag_size_m:
        Physical tag size in metres.
    distance_m:
        Measured distance from camera to tag in metres.
    tag_pixel_width:
        Observed tag width in pixels.
    image_width, image_height:
        Frame dimensions.

    Returns
    -------
    (fx, fy, cx, cy) — fx ≈ fy for square pixels.
    """
    fx = (tag_pixel_width * distance_m) / tag_size_m
    fy = fx  # Assume square pixels
    cx = image_width / 2.0
    cy = image_height / 2.0
    return fx, fy, cx, cy


def _save_calibration(
    path: str,
    width: int,
    height: int,
    fx: float,
    fy: float,
    cx: float,
    cy: float,
) -> None:
    """Save calibration to TOML file."""
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "[profile]",
        f"width = {width}",
        f"height = {height}",
        'reprojection_error = 0.0',
        "",
        "[profile.camera_matrix]",
        f"fx = {fx:.6f}",
        f"fy = {fy:.6f}",
        f"cx = {cx:.6f}",
        f"cy = {cy:.6f}",
        "",
        "[profile.dist_coeffs]",
        "k1 = 0.0",
        "k2 = 0.0",
        "p1 = 0.0",
        "p2 = 0.0",
        "k3 = 0.0",
        "",
    ]
    p.write_text("\n".join(lines), encoding="utf-8")
    LOGGER.info("Calibration saved to %s", p.resolve())


def run_focal_finder(args: argparse.Namespace) -> int:
    """Run the interactive focal length finder."""
    LOGGER.info("=" * 50)
    LOGGER.info("FOCAL LENGTH FINDER")
    LOGGER.info("=" * 50)
    LOGGER.info("1. Dat tag cach camera DUNG 1 met (dung thuoc do)")
    LOGGER.info("2. Man hinh se hien tag -> nhan SPACE de tinh")
    LOGGER.info("3. Nhan q/Esc de thoat")
    LOGGER.info("=" * 50)

    tag_size_m = args.tag_size_mm / 1000.0
    distance_m = args.distance_m

    cfg = load_config(args.config)
    camera = make_camera_source(
        cfg.camera_source or cfg.camera_index,
        width=cfg.camera_width,
        height=cfg.camera_height,
        fps=cfg.camera_fps,
    )
    try:
        camera.open()
    except Exception:
        LOGGER.exception("Cannot open configured camera source")
        camera.release()
        return 1

    detector = Detector(families=cfg.apriltag_family)
    w_cam, h_cam = cfg.camera_width, cfg.camera_height

    fx_calibrated = None

    try:
        while True:
            frame, _captured_at_s = camera.read()
            if frame is None:
                continue
            h_cam, w_cam = frame.shape[:2]

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            results = detector.detect(gray)
            display = frame.copy()

            # Lay tag dau tien phat hien duoc (khong phu thuoc ID)
            tag_detected = results[0] if results else None

            if tag_detected is not None:
                # Draw tag outline
                corners = tag_detected.corners.astype(np.int32).reshape((-1, 1, 2))
                cv2.polylines(display, [corners], True, (0, 255, 0), 2)

                # Calculate pixel width
                c = tag_detected.corners
                px_width = max(
                    np.linalg.norm(c[0] - c[1]),
                    np.linalg.norm(c[2] - c[3]),
                    np.linalg.norm(c[0] - c[3]),
                    np.linalg.norm(c[1] - c[2]),
                )

                # Estimate focal length
                fx_est = (px_width * distance_m) / tag_size_m
                info = (
                    f"ID {tag_detected.tag_id}  "
                    f"pixel_w={px_width:.0f}px  "
                    f"tag={args.tag_size_mm:.0f}mm  "
                    f"dist={distance_m:.1f}m  "
                    f"fx={fx_est:.0f}"
                )
                cv2.putText(display, info, (8, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
                cv2.putText(
                    display,
                    "SPACE: save  q: quit",
                    (8, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 0), 1,
                )
            else:
                cv2.putText(
                    display, "Dang tim tag de tinh focal...",
                    (8, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2,
                )

            cv2.imshow(_WIN, display)
            key = cv2.waitKey(10) & 0xFF

            if key in (ord("q"), 27):
                break
            if key == ord(" ") and tag_detected is not None:
                c = tag_detected.corners
                px_width = max(
                    np.linalg.norm(c[0] - c[1]),
                    np.linalg.norm(c[2] - c[3]),
                )
                fx, fy, cx, cy = _calculate_focal_length(
                    tag_size_m, distance_m, px_width, w_cam, h_cam,
                )
                fx_calibrated = fx
                _save_calibration(args.output, w_cam, h_cam, fx, fy, cx, cy)
                LOGGER.info("fx=%.1f, fy=%.1f, cx=%.1f, cy=%.1f", fx, fy, cx, cy)
                LOGGER.info("Saved! Nhan q de thoat.")
                # Show confirmation
                cv2.putText(
                    display, f"DA LUU! fx={fx:.0f}",
                    (8, 100), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2,
                )
                cv2.imshow(_WIN, display)
                cv2.waitKey(2000)

    finally:
        camera.release()
        try:
            cv2.destroyWindow(_WIN)
        except cv2.error:
            pass

    if fx_calibrated:
        LOGGER.info("Focal length found: fx=%.1f", fx_calibrated)
        LOGGER.info("Dung file: %s", args.output)
        LOGGER.info("Cap nhat config.local.toml:")
        LOGGER.info("  calibration_path = \"%s\"", args.output)
        LOGGER.info("  tag_size_m = %.3f", tag_size_m)
        return 0
    else:
        LOGGER.info("Khong co calibration nao duoc luu.")
        return 1


if __name__ == "__main__":
    parser = _build_parser()
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )
    sys.exit(run_focal_finder(args))

