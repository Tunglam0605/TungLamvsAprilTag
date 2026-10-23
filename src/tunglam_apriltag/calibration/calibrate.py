"""Interactive camera calibration script.

Usage::

    python -m tunglam_apriltag.calibration.calibrate \\
        --rows 9 --cols 6 \\
        --square-mm 25.0 \\
        --output calibration/my_camera.toml

Press **Space** to capture a chessboard frame, **q** / **Esc** to finish.
"""

from __future__ import annotations

import argparse
import logging
import pathlib
import sys

import cv2
import numpy as np

from tunglam_apriltag.camera.factory import make_camera_source
from tunglam_apriltag.config import load_config

LOGGER = logging.getLogger(__name__)
_WINDOW_NAME = "Calibration"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="OpenCV chessboard camera calibration.")
    p.add_argument(
        "--rows",
        type=int,
        default=9,
        help="Number of internal chessboard corners per row (default: 9).",
    )
    p.add_argument(
        "--cols",
        type=int,
        default=6,
        help="Number of internal chessboard corners per column (default: 6).",
    )
    p.add_argument(
        "--square-mm",
        type=float,
        required=True,
        help="Chessboard square side length in millimetres.",
    )
    p.add_argument(
        "--output",
        type=str,
        default="calibration/my_camera.toml",
        help="Output TOML file path (default: calibration/my_camera.toml).",
    )
    p.add_argument(
        "--config",
        type=str,
        default=None,
        help="Camera configuration TOML (default: config/default.toml).",
    )
    p.add_argument(
        "--min-frames",
        type=int,
        default=15,
        help="Minimum number of frames required (default: 15).",
    )
    return p


def _capture_frames(
    config_path: str | None,
    pattern_size: tuple[int, int],
    min_frames: int,
) -> list[np.ndarray]:
    """Capture chessboard images from the camera.

    Returns a list of grayscale images that passed OpenCV's
    ``findChessboardCorners``.
    """
    cfg = load_config(config_path)
    camera = make_camera_source(
        cfg.camera_source or cfg.camera_index,
        width=cfg.camera_width,
        height=cfg.camera_height,
        fps=cfg.camera_fps,
    )
    try:
        camera.open()
    except Exception:
        camera.release()
        raise

    captured: list[np.ndarray] = []
    LOGGER.info(
        "Press SPACE to capture a frame (%d/%d), q/Esc to finish",
        len(captured),
        min_frames,
    )

    try:
        while True:
            frame, _captured_at_s = camera.read()
            if frame is None:
                LOGGER.warning("Failed to read frame")
                continue

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            found, corners = cv2.findChessboardCorners(
                gray, pattern_size, cv2.CALIB_CB_ADAPTIVE_THRESH + cv2.CALIB_CB_NORMALIZE_IMAGE
            )

            display = frame.copy()
            if found:
                cv2.drawChessboardCorners(display, pattern_size, corners, found)
                status = f"FOUND ({len(captured)}/{min_frames})"
            else:
                status = f"No chessboard ({len(captured)}/{min_frames})"

            cv2.putText(
                display, status, (8, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2
            )
            cv2.imshow(_WINDOW_NAME, display)

            key = cv2.waitKey(10) & 0xFF
            if key in (ord("q"), 27):
                LOGGER.info("Calibration cancelled by user")
                break
            if key == ord(" ") and found:
                captured.append(gray)
                LOGGER.info("Captured frame %d/%d", len(captured), min_frames)
                if len(captured) >= min_frames:
                    LOGGER.info("Minimum frames reached — finishing capture")
                    break

    finally:
        camera.release()
        cv2.destroyWindow(_WINDOW_NAME)

    return captured


def _run_calibration(
    frames: list[np.ndarray],
    pattern_size: tuple[int, int],
    square_size_mm: float,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Run OpenCV calibration on captured frames.

    Returns (camera_matrix, dist_coeffs, reprojection_error).
    """
    obj_points: list[np.ndarray] = []
    img_points: list[np.ndarray] = []

    # Prepare object points (z=0 plane)
    objp = np.zeros((pattern_size[0] * pattern_size[1], 3), np.float32)
    objp[:, :2] = np.mgrid[0 : pattern_size[0], 0 : pattern_size[1]].T.reshape(-1, 2)
    objp *= square_size_mm / 1000.0  # convert to metres

    for gray in frames:
        found, corners = cv2.findChessboardCorners(gray, pattern_size)
        if found:
            obj_points.append(objp)
            img_points.append(corners)

    if len(obj_points) < 3:
        raise RuntimeError(
            f"Only {len(obj_points)} valid frames — need at least 3 for calibration"
        )

    h, w = frames[0].shape
    ret, camera_matrix, dist, rvecs, tvecs = cv2.calibrateCamera(
        obj_points, img_points, (w, h), cameraMatrix=None, distCoeffs=None
    )

    return camera_matrix, dist, ret  # ret is RMS reprojection error in pixels


def _save_profile(
    output_path: pathlib.Path,
    width: int,
    height: int,
    camera_matrix: np.ndarray,
    dist: np.ndarray,
    reprojection_error: float,
) -> None:
    """Save the calibration profile as a TOML file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "[profile]",
        f'width = {width}',
        f'height = {height}',
        f'reprojection_error = {reprojection_error:.6f}',
        "",
        "[profile.camera_matrix]",
        f"fx = {camera_matrix[0, 0]:.6f}",
        f"fy = {camera_matrix[1, 1]:.6f}",
        f"cx = {camera_matrix[0, 2]:.6f}",
        f"cy = {camera_matrix[1, 2]:.6f}",
        "",
        "[profile.dist_coeffs]",
        f"k1 = {dist[0, 0]:.6f}",
        f"k2 = {dist[0, 1]:.6f}",
        f"p1 = {dist[0, 2]:.6f}",
        f"p2 = {dist[0, 3]:.6f}",
        f"k3 = {dist[0, 4]:.6f}",
        "",
    ]

    output_path.write_text("\n".join(lines), encoding="utf-8")
    LOGGER.info(
        "Calibration saved to %s (reprojection error: %.3f px)",
        output_path,
        reprojection_error,
    )


def main() -> None:
    """Run the chessboard calibration CLI and save the resulting profile."""
    parser = _build_parser()
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )

    pattern_size = (args.rows, args.cols)
    square_size_m = args.square_mm

    frames = _capture_frames(args.config, pattern_size, args.min_frames)
    if len(frames) == 0:
        LOGGER.error("No frames captured — calibration aborted")
        sys.exit(1)

    camera_matrix, dist, rms = _run_calibration(frames, pattern_size, square_size_m)

    h, w = frames[0].shape
    _save_profile(pathlib.Path(args.output), w, h, camera_matrix, dist, rms)

    LOGGER.info("Calibration complete — camera matrix:\n%s", camera_matrix)
    LOGGER.info("Distortion coefficients: %s", dist.flatten().tolist())


if __name__ == "__main__":
    main()

