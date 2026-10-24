"""Monitoring API projects only bounded, non-credential camera diagnostics."""

from __future__ import annotations

import pytest


def _camera() -> dict[str, object]:
    return {
        "id": "camera-a",
        "label": "A",
        "zone": "zone",
        "enabled": True,
        "state": "online",
        "error": None,
        "fps": 12.0,
        "last_frame_at": 100.0,
        "last_processed_frame_at": None,
        "reconnect_count": 2,
        "consecutive_processing_failures": 0,
        "capture_thread_alive": True,
        "processing_thread_alive": True,
        "source": "rtsp://operator:camera-secret@host",
        "reference_path": "/private/pixel-secret",
    }


def test_monitoring_camera_health_redacts_source_and_detection_details() -> None:
    from tunglam_apriltag.web.monitoring_projection import project_camera_health

    health = project_camera_health([_camera()])

    assert health == [
        {
            "id": "camera-a",
            "label": "A",
            "zone": "zone",
            "state": "online",
            "error": None,
            "last_frame_at": 100.0,
            "last_processed_frame_at": None,
            "reconnect_count": 2,
            "consecutive_processing_failures": 0,
            "capture_thread_alive": True,
            "processing_thread_alive": True,
        }
    ]
    assert "secret" not in repr(health)


def test_monitoring_metrics_age_and_fps_fallback_keep_existing_contract() -> None:
    from tunglam_apriltag.web.monitoring_projection import project_camera_metrics

    camera = _camera()
    metrics = project_camera_metrics([camera], now=100.123)

    assert metrics[0]["id"] == "camera-a"
    assert metrics[0]["processing_fps"] == 12.0
    assert metrics[0]["capture_fps"] is None
    assert metrics[0]["captured_frames"] == 0
    assert metrics[0]["frame_age_ms"] == pytest.approx(123.0)
    assert metrics[0]["processing_age_ms"] is None
    assert metrics[0]["recognition_pixel_format"] == "bgr24"
    assert "source" not in metrics[0]
    assert "secret" not in repr(metrics)

    camera["last_frame_at"] = 200.0
    assert project_camera_metrics([camera], now=100.0)[0]["frame_age_ms"] == 0.0


def test_monitoring_metric_age_handles_unknown_or_future_timestamps() -> None:
    from tunglam_apriltag.web.monitoring_projection import age_ms

    assert age_ms(None, 100.0) is None
    assert age_ms(101.0, 100.0) == 0.0
    assert age_ms(99.5, 100.0) == pytest.approx(500.0)
