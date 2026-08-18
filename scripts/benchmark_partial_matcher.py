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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    args = parser.parse_args()
    if args.iterations < 1 or args.width < 640 or args.height < 480:
        parser.error("iterations and frame dimensions are too small")

    sample = cv2.imread(
        str(
            Path(__file__).resolve().parents[1]
            / "src/tunglam_apriltag/web_assets/apriltag-sample-tagStandard41h12.png"
        )
    )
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
        matcher = PartialTagMatcher(
            get_expected_pattern("tagStandard41h12", 0),
            corners,
            normalized_roi=(
                roi_left / args.width,
                roi_top / args.height,
                (roi_right - roi_left) / args.width,
                (roi_bottom - roi_top) / args.height,
            ),
        )
        commissioned_result = matcher.match(frame)
        if not commissioned_result.visible:
            raise RuntimeError("commissioned sample tag did not pass partial-bit matching")
        detector_fps, detector_ms = _benchmark(lambda: detector.detect(packet), args.iterations)
        matcher_fps, matcher_ms = _benchmark(lambda: matcher.match(frame), args.iterations)
    finally:
        detector.close()
    print(
        json.dumps(
            {
                "frame": f"{args.width}x{args.height}",
                "iterations": args.iterations,
                "apriltag_detector": {
                    "fps": round(detector_fps, 2),
                    "latency_ms": round(detector_ms, 3),
                },
                "partial_bit_matcher": {
                    "fps": round(matcher_fps, 2),
                    "latency_ms": round(matcher_ms, 3),
                    "visibility_percent": round(
                        commissioned_result.tag_visibility_percent, 1
                    ),
                },
                "speedup": round(matcher_fps / detector_fps, 2),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
