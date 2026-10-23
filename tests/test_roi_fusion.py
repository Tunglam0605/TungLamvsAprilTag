"""Quality-preserving ROI fusion for high-resolution multi-camera detection."""

import pytest

from tunglam_apriltag.camera.models import CameraConfig, ROIRegion


def _camera(
    rois: tuple[ROIRegion, ...],
    *,
    performance_mode: str = "auto",
    detector_mode: str = "apriltag",
) -> CameraConfig:
    return CameraConfig(
        camera_id="cam-a",
        label="Camera A",
        zone="Kho",
        source="rtsp://camera.invalid/main",
        width=4000,
        height=2000,
        rois=rois,
        performance_mode=performance_mode,
        detector_mode=detector_mode,
    )


def test_auto_apriltag_fuses_adjacent_rois_without_rescaling_source_pixels() -> None:
    config = _camera(
        (
            ROIRegion(0.0, 0.0, 0.2, 0.2),
            ROIRegion(0.2, 0.0, 0.2, 0.2),
        )
    )

    effective = config.detector_rois()

    assert effective == (ROIRegion(0.0, 0.0, 0.4, 0.2),)
    assert effective[0].bounds((2000, 4000, 3)) == (0, 0, 1600, 400)
    assert config.width == 4000
    assert config.height == 2000


def test_auto_apriltag_keeps_sparse_rois_separate_when_union_would_scan_large_gap() -> None:
    rois = (
        ROIRegion(0.0, 0.0, 0.2, 0.2),
        ROIRegion(0.8, 0.8, 0.2, 0.2),
    )
    config = _camera(rois)

    assert config.detector_rois() == rois
    assert config.detector_roi_area() == pytest.approx(0.08)


def test_manual_mode_preserves_exact_engineer_roi_contract() -> None:
    rois = (
        ROIRegion(0.0, 0.0, 0.2, 0.2),
        ROIRegion(0.2, 0.0, 0.2, 0.2),
    )
    config = _camera(rois, performance_mode="manual")

    assert config.detector_rois() == rois
    assert config.configured_detector_rois() == rois


def test_bit_match_preserves_individual_slot_regions() -> None:
    rois = (
        ROIRegion(0.0, 0.0, 0.2, 0.2),
        ROIRegion(0.2, 0.0, 0.2, 0.2),
    )
    config = _camera(rois, detector_mode="bit_match")

    assert config.detector_rois() == rois
