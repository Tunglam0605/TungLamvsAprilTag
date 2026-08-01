"""app_parking.py — Chế độ quản lý bãi đỗ / kho hàng.

Thay vì pose 3D, app này chỉ:
    1. Mở camera → detect AprilTag
    2. Đếm số tag thấy được
    3. Liệt kê danh sách ID — ô nào có tag = có hàng, ô nào không = trống
    4. Dashboard hiển thị bảng trạng thái rõ ràng

Cách chạy:
    python -m tunglam_apriltag.app_parking --config config/config.local.toml

Cấu hình (config/config.local.toml):
    [parking]
    known_ids = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]   # Danh sách mã tất cả ô
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

import cv2
import numpy as np

from tunglam_apriltag import __version__
from tunglam_apriltag.camera.opencv_camera import OpencvCamera
from tunglam_apriltag.compat.toml import load as load_toml
from tunglam_apriltag.config import load_config
from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.models import FramePacket

LOGGER = logging.getLogger(__name__)

# Màu sắc (BGR)
_COLOR_GREEN = (0, 255, 0)
_COLOR_RED = (0, 0, 255)
_COLOR_YELLOW = (0, 255, 255)
_COLOR_CYAN = (255, 255, 0)
_COLOR_WHITE = (255, 255, 255)
_FONT = cv2.FONT_HERSHEY_SIMPLEX


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


def _load_known_ids(config_path: str | None = None) -> list[int]:
    """Đọc danh sách known_ids từ file config."""
    # Đọc raw TOML để lấy [parking] section
    try:
        path = config_path or _find_default_config()
        with open(path, "rb") as fh:
            raw: dict = load_toml(fh)
        known = raw.get("parking", {}).get("known_ids", [])
        return list(known)
    except Exception:
        pass

    # Mặc định: tự sinh ID 0-9
    return list(range(10))


def _find_default_config() -> str:
    """Tìm file config mặc định."""
    import pathlib
    p = pathlib.Path(__file__).resolve().parent.parent.parent / "config" / "default.toml"
    if p.is_file():
        return str(p)
    return ""


def _load_allowed_ids(cli_ids: str | None, config_path: str | None) -> set[int]:
    """Gộp known_ids từ CLI và từ config."""
    if cli_ids:
        try:
            return set(int(x.strip()) for x in cli_ids.split(",") if x.strip())
        except ValueError:
            LOGGER.warning("Invalid --ids format, using from config")
    return set(_load_known_ids(config_path))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tunglam-apriltag-parking",
        description="AprilTag parking lot / warehouse monitoring.",
    )
    parser.add_argument("--config", type=str, default=None)
    parser.add_argument("--ids", type=str, default=None,
                        help="Known tag IDs separated by commas (vd: 0,1,2,3)")
    parser.add_argument("--log-level", type=str, default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    parser.add_argument("--version", action="version",
                        version=f"tunglam-apriltag {__version__}")
    return parser


def _draw_dashboard(
    frame: np.ndarray,
    all_ids: set[int],
    found_ids: set[int],
    fps: float,
) -> None:
    """Vẽ dashboard bãi đỗ lên frame."""
    h, w = frame.shape[:2]

    # Panel nền trong suốt (bên phải)
    panel_w = 260
    overlay = frame.copy()
    cv2.rectangle(overlay, (w - panel_w, 0), (w, h), (30, 30, 30), -1)
    cv2.addWeighted(overlay, 0.85, frame, 0.15, 0, frame)

    # Viền panel
    cv2.rectangle(frame, (w - panel_w, 0), (w - 1, h - 1), _COLOR_CYAN, 2)

    # Tiêu đề
    x0 = w - panel_w + 12
    y0 = 30
    cv2.putText(
        frame, "BAI DO - WAREHOUSE", (x0, y0),
        _FONT, 0.55, _COLOR_CYAN, 2, cv2.LINE_AA,
    )

    total = len(all_ids)
    occupied = len(found_ids)
    empty = total - occupied
    y = y0
    for label, val, color in [
        (f"Tong o: {total}", None, _COLOR_WHITE),
        (f"Co hang: {occupied}", None, _COLOR_GREEN),
        (f"Trong: {empty}", None, _COLOR_RED if empty > 0 else _COLOR_GREEN),
        (f"FPS: {fps:.1f}", None, _COLOR_YELLOW),
    ]:
        y += 24
        cv2.putText(frame, label, (x0, y), _FONT, 0.5, color, 1, cv2.LINE_AA)

    sep_y = y + 8
    cv2.line(frame, (x0, sep_y), (x0 + panel_w - 24, sep_y), _COLOR_CYAN, 1)

    # Danh sách ô — mỗi ô 1 dòng
    y_row = y0 + 122
    item_h = 24
    cols_per_row = 2  # 2 cột
    col_w = (panel_w - 24) // cols_per_row

    sorted_ids = sorted(all_ids)
    for i, tid in enumerate(sorted_ids):
        col_idx = i % cols_per_row
        row_idx = i // cols_per_row
        x_cell = x0 + col_idx * col_w
        y_cell = y_row + row_idx * item_h

        if tid in found_ids:
            status = "CO HANG"
            color = _COLOR_GREEN
            bg = (0, 60, 0)
        else:
            status = "TRONG"
            color = _COLOR_RED
            bg = (60, 0, 0)
        cv2.rectangle(frame, (x_cell, y_cell - 14), (x_cell + col_w - 4, y_cell + 4), bg, -1)
        lbl = f"  ID {tid:2d}: {status}"
        cv2.putText(frame, lbl, (x_cell, y_cell), _FONT, 0.4, color, 1, cv2.LINE_AA)


def _draw_tags_on_frame(frame: np.ndarray, detections: list, found_ids: set[int]) -> None:
    """Vẽ khung và ID cho từng tag."""
    for det in detections:
        # Khung xanh
        pts = det.corners_px.reshape((-1, 1, 2)).astype(np.int32)
        cv2.polylines(frame, [pts], isClosed=True, color=_COLOR_GREEN, thickness=2)
        # ID
        cx, cy = int(det.center_px[0]), int(det.center_px[1])
        lbl = f"ID {det.tag_id}"
        cv2.putText(frame, lbl, (cx - 20, cy), _FONT, 0.6, _COLOR_GREEN, 2, cv2.LINE_AA)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    _setup_logging(args.log_level)

    LOGGER.info("TungLamvsAprilTag v%s - Parking Mode", __version__)

    # Load danh sách ô
    all_ids = _load_allowed_ids(args.ids, args.config)
    if not all_ids:
        LOGGER.error("No known tag IDs configured. Use --ids or [parking] section.")
        sys.exit(1)
    LOGGER.info("Known IDs: %s", sorted(all_ids))

    # Load config
    config = load_config(args.config)

    # Camera
    camera = OpencvCamera(
        index=config.camera_index,
        source=config.camera_source,
        width=config.camera_width,
        height=config.camera_height,
        fps=config.camera_fps,
    )
    detector = AprilTagDetector(family=config.apriltag_family)

    fps_counter = _FpsCounter()
    window_name = "Parking Monitor"
    LOGGER.info("Press 'q' or 'Esc' to exit")

    with camera:
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
        for frame_bgr, captured_at_s in camera:
            packet = FramePacket(frame_bgr=frame_bgr, captured_at_s=captured_at_s, sequence=0)
            detections = detector.detect(packet)

            # Lọc các ID trong danh sách quản lý
            found_ids = set(d.tag_id for d in detections if d.tag_id in all_ids)

            # FPS
            now = time.monotonic()
            fps_counter.tick(now)

            # Vẽ
            display = frame_bgr.copy()
            _draw_tags_on_frame(display, detections, found_ids)
            _draw_dashboard(display, all_ids, found_ids, fps_counter.fps)

            cv2.imshow(window_name, display)
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break

    cv2.destroyWindow(window_name)
    LOGGER.info("Parking mode ended. Last status: %d/%d occupied", len(found_ids), len(all_ids))


class _FpsCounter:
    def __init__(self) -> None:
        self.frame_count = 0
        self.fps = 0.0
        self._start = time.monotonic()
        self._frames = 0

    def tick(self, now: float) -> None:
        self.frame_count += 1
        self._frames += 1
        elapsed = now - self._start
        if elapsed >= 1.0:
            self.fps = self._frames / elapsed
            self._start = now
            self._frames = 0


if __name__ == "__main__":
    main()
