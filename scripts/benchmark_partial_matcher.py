"""Compare standard AprilTag decoding with commissioned partial-bit matching."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np

from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector
from tunglam_apriltag.detection.partial_tag_matcher import PartialTagMatcher
from tunglam_apriltag.detection.tag_reference import get_expected_pattern
from tunglam_apriltag.models import FramePacket


def _benchmark(callable_, iterations: int) -> tuple[float, float]:
    for _ in range(5):
        callable_()
    started = time.perf_counter()
    for _ in range(iterations):
        callable_()
    elapsed = time.perf_counter() - started
    return iterations / elapsed, elapsed * 1000.0 / iterations


def _transport_mib(width: int, height: int, channels: float, fps: float) -> dict[str, float]:
    """Return deterministic raw-frame transport size independent of hardware."""
    bytes_per_frame = width * height * channels
    return {
        "mib_per_frame": round(bytes_per_frame / (1024.0**2), 3),
        "mib_per_second": round(bytes_per_frame * fps / (1024.0**2), 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=float, default=15.0)
    args = parser.parse_args()
    if args.iterations < 1 or args.width < 640 or args.height < 480 or args.fps <= 0:
        parser.error("iterations and frame dimensions are too small")

    relative_asset = Path(
        "src/tunglam_apriltag/web_assets/apriltag-sample-tagStandard41h12.png"
    )
    project_root = Path(__file__).resolve().parents[1]
    if not (project_root / relative_asset).is_file():
        project_root = Path.cwd()
    sample = cv2.imread(str(project_root / relative_asset))
    if sample is None:
        raise RuntimeError("AprilTag sample asset is unavailable")
    tag_size = min(args.height // 2 // 9 * 9, args.width // 2 // 9 * 9)
    tag = cv2.resize(sample, (tag_size, tag_size), interpolation=cv2.INTER_NEAREST)
    frame = np.full((args.height, args.width, 3), 255, dtype=np.uint8)
    top = (args.height - tag_size) // 2
    left = (args.width - tag_size) // 2
    frame[top : top + tag_size, left : left + tag_size] = tag
    padding = max(4, tag_size // 10)
    roi_left = max(0, left - padding)
    roi_top = max(0, top - padding)
    roi_right = min(args.width, left + tag_size + padding)
    roi_bottom = min(args.height, top + tag_size + padding)
    detector_frame = frame[roi_top:roi_bottom, roi_left:roi_right]
    detector = AprilTagDetector(
        family="tagStandard41h12",
        threads=1,
        quad_decimate=1.0,
        refine_edges=False,
        minimum_decision_margin=0.0,
    )
    packet = FramePacket(detector_frame, time.monotonic(), 1)
    try:
        detections = detector.detect(packet)
        detection = next(item for item in detections if item.tag_id == 0)
        corners = tuple(
            (
                (float(x) + roi_left) / args.width,
                (float(y) + roi_top) / args.height,
            )
            for x, y in detection.corners_px.tolist()
        )
        matcher_bgr = PartialTagMatcher(
            get_expected_pattern("tagStandard41h12", 0),
            corners,
            normalized_roi=(
                roi_left / args.width,
                roi_top / args.height,
                (roi_right - roi_left) / args.width,
                (roi_bottom - roi_top) / args.height,
            ),
        )
        matcher_gray = PartialTagMatcher(
            get_expected_pattern("tagStandard41h12", 0),
            corners,
            normalized_roi=(
                roi_left / args.width,
                roi_top / args.height,
                (roi_right - roi_left) / args.width,
                (roi_bottom - roi_top) / args.height,
            ),
        )
        grayscale = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        commissioned_result = matcher_bgr.match(frame)
        gray_result = matcher_gray.match(grayscale)
        if not commissioned_result.visible or not gray_result.visible:
            raise RuntimeError("commissioned sample tag did not pass partial-bit matching")
        detector_fps, detector_ms = _benchmark(lambda: detector.detect(packet), args.iterations)
        matcher_bgr_fps, matcher_bgr_ms = _benchmark(
            lambda: matcher_bgr.match(frame), args.iterations
        )
        matcher_gray_fps, matcher_gray_ms = _benchmark(
            lambda: matcher_gray.match(grayscale), args.iterations
        )
        bgr_copy_fps, bgr_copy_ms = _benchmark(frame.copy, args.iterations)
        gray_copy_fps, gray_copy_ms = _benchmark(grayscale.copy, args.iterations)
        full_gray_fps, full_gray_ms = _benchmark(
            lambda: cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), args.iterations
        )
        roi_gray_fps, roi_gray_ms = _benchmark(
            lambda: cv2.cvtColor(
                frame[roi_top:roi_bottom, roi_left:roi_right],
                cv2.COLOR_BGR2GRAY,
            ),
            args.iterations,
        )
    finally:
        detector.close()
    print(
        json.dumps(
            {
                "frame": f"{args.width}x{args.height}",
                "source_fps": args.fps,
                "iterations": args.iterations,
                "raw_transport": {
                    "bgr24": _transport_mib(args.width, args.height, 3.0, args.fps),
                    "gray8": _transport_mib(args.width, args.height, 1.0, args.fps),
                    "nv12": _transport_mib(args.width, args.height, 1.5, args.fps),
                    "gray8_reduction_percent": 66.667,
                },
                "memory_and_preprocess": {
                    "bgr_copy": {
                        "fps": round(bgr_copy_fps, 2),
                        "latency_ms": round(bgr_copy_ms, 3),
                    },
                    "gray_copy": {
                        "fps": round(gray_copy_fps, 2),
                        "latency_ms": round(gray_copy_ms, 3),
                    },
                    "full_bgr_to_gray": {
                        "fps": round(full_gray_fps, 2),
                        "latency_ms": round(full_gray_ms, 3),
                    },
                    "roi_bgr_to_gray": {
                        "fps": round(roi_gray_fps, 2),
                        "latency_ms": round(roi_gray_ms, 3),
                    },
                },
                "apriltag_detector": {
                    "fps": round(detector_fps, 2),
                    "latency_ms": round(detector_ms, 3),
                },
                "partial_bit_matcher_bgr": {
                    "fps": round(matcher_bgr_fps, 2),
                    "latency_ms": round(matcher_bgr_ms, 3),
                    "visibility_percent": round(
                        commissioned_result.tag_visibility_percent, 1
                    ),
                },
                "partial_bit_matcher_gray": {
                    "fps": round(matcher_gray_fps, 2),
                    "latency_ms": round(matcher_gray_ms, 3),
                    "visibility_percent": round(gray_result.tag_visibility_percent, 1),
                },
                "speedup_bgr_vs_detector": round(matcher_bgr_fps / detector_fps, 2),
                "gray_matcher_speedup_vs_bgr": round(
                    matcher_gray_fps / matcher_bgr_fps, 2
                ),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
