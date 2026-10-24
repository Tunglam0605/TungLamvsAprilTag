"""Strict camera health and performance projections for monitoring endpoints."""

from __future__ import annotations

from typing import Any


def age_ms(timestamp: float | None, now: float) -> float | None:
    """Never expose negative age for clock-adjusted/wall-clock timestamps."""
    return None if timestamp is None else max(0.0, (now - timestamp) * 1000)


def project_camera_health(cameras: list[dict[str, Any]]) -> list[dict[str, object]]:
    """Build a credential-free health subset for each camera snapshot."""
    return [
        {
            key: camera[key]
            for key in (
                "id",
                "label",
                "zone",
                "state",
                "error",
                "last_frame_at",
                "last_processed_frame_at",
                "reconnect_count",
                "consecutive_processing_failures",
                "capture_thread_alive",
                "processing_thread_alive",
            )
        }
        for camera in cameras
    ]


def project_camera_metrics(
    cameras: list[dict[str, Any]],
    *,
    now: float,
) -> list[dict[str, Any]]:
    """Project bounded monitoring counters without metadata or source URLs."""
    return [
        {
            "id": camera["id"],
            "enabled": camera["enabled"],
            "state": camera["state"],
            "capture_fps": camera.get("capture_fps"),
            "processing_fps": camera.get("processing_fps", camera.get("fps")),
            "capture_fps_sample": camera.get("capture_fps_sample"),
            "processing_fps_sample": camera.get("processing_fps_sample"),
            "detector_latency_ms": camera.get("detector_latency_ms"),
            "pipeline_latency_ms": camera.get("pipeline_latency_ms"),
            "jpeg_latency_ms": camera.get("jpeg_latency_ms"),
            "geometry_verifier_latency_ms": camera.get(
                "geometry_verifier_latency_ms"
            ),
            "grayscale_latency_ms": camera.get("grayscale_latency_ms"),
            "bit_match_latency_ms": camera.get("bit_match_latency_ms"),
            "alignment_search_latency_ms": camera.get(
                "alignment_search_latency_ms"
            ),
            "captured_frames": camera.get("captured_frames", 0),
            "processed_frames": camera.get("processed_frames", 0),
            "skipped_frames": camera.get("skipped_frames", 0),
            "frame_bytes": camera.get("frame_bytes", 0),
            "recognition_pixel_format": camera.get(
                "recognition_pixel_format", "bgr24"
            ),
            "recognition_transport_reason": camera.get(
                "recognition_transport_reason"
            ),
            "recognition_transport_mib_s": camera.get(
                "recognition_transport_mib_s", 0.0
            ),
            "preview_clients": camera.get("preview_clients", 0),
            "configured_fps": camera.get("configured_fps"),
            "capture_fps_limit": camera.get("capture_fps_limit"),
            "performance_mode": camera.get("performance_mode"),
            "decode_backend": camera.get("decode_backend"),
            "decode_fallback_reason": camera.get("decode_fallback_reason"),
            "detector_backend": camera.get("detector_backend"),
            "effective_detector_threads": camera.get(
                "effective_detector_threads"
            ),
            "effective_detector_width": camera.get("effective_detector_width"),
            "effective_detector_height": camera.get("effective_detector_height"),
            "effective_quad_decimate": camera.get("effective_quad_decimate"),
            "detector_scale": camera.get("detector_scale"),
            "adaptive_state": camera.get("adaptive_state"),
            "adaptive_reason": camera.get("adaptive_reason"),
            "last_frame_at": camera["last_frame_at"],
            "last_processed_frame_at": camera["last_processed_frame_at"],
            "frame_age_ms": age_ms(camera["last_frame_at"], now),
            "processing_age_ms": age_ms(
                camera["last_processed_frame_at"], now
            ),
            "reconnect_count": camera["reconnect_count"],
            "consecutive_processing_failures": camera[
                "consecutive_processing_failures"
            ],
            "capture_thread_alive": camera["capture_thread_alive"],
            "processing_thread_alive": camera["processing_thread_alive"],
        }
        for camera in cameras
    ]
