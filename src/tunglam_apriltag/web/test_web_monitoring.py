"""Tests for the authenticated multi-camera warehouse monitor server."""

from __future__ import annotations

import json
import math
import pathlib
import threading
import time
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import pytest

from tunglam_apriltag.camera import manager as monitoring
from tunglam_apriltag.camera.health import FrameHealth, runtime_state
from tunglam_apriltag.camera.manager import (
    CameraConfig,
    CameraMonitorManager,
    load_monitoring_config,
    monitoring_config_from_mapping,
    save_monitoring_config,
)
from tunglam_apriltag.camera.models import CameraSnapshot
from tunglam_apriltag.detection.partial_tag_matcher import (
    SlotVisibilityEvidence,
    TagVisibilityResult,
)
from tunglam_apriltag.detection.tag_reference import get_expected_pattern
from tunglam_apriltag.models import TagDetection
from tunglam_apriltag.warehouse import slot_observer
from tunglam_apriltag.warehouse.observations import SlotObservation
from tunglam_apriltag.warehouse.slot_observer import TagPresenceIndex
from tunglam_apriltag.web.assets import load_asset
from tunglam_apriltag.webui import PAGE, WebUiApplication, make_handler


def test_bit_match_reference_config_round_trips_without_changing_old_defaults(
    tmp_path: pathlib.Path,
) -> None:
    pattern = get_expected_pattern("tagStandard41h12", 17)
    mapping = {
        "schema_version": 2,
        "warehouse": {
            "family": "tagStandard41h12",
            "rows": 1,
            "columns": 1,
            "start_tag_id": 17,
        },
        "cameras": [
            {
                **_camera_payload(),
                "detector_mode": "bit_match",
                "bit_match_visible_threshold": 0.57,
                "bit_match_minimum_matched_bits": 18,
                "draw_detections": True,
                "debug_enabled": True,
            }
        ],
        "webui": {
            "reference_rescan_interval_s": 300.0,
            "reference_rescan_confirmation_samples": 3,
        },
        "slots": [
            {
                "id": "A01",
                "row": 1,
                "column": 1,
                "tag_id": 17,
                "views": [
                    {
                        "camera_id": "gate-a",
                        "roi_x": 0.1,
                        "roi_y": 0.2,
                        "roi_width": 0.3,
                        "roi_height": 0.4,
                        "reference_version": 1,
                        "reference_family": "tagStandard41h12",
                        "reference_tag_id": 17,
                        "reference_expected_bits": pattern.expected_bits,
                        "reference_corners": [
                            [0.12, 0.5],
                            [0.35, 0.5],
                            [0.35, 0.25],
                            [0.12, 0.25],
                        ],
                        "reference_source": "manual",
                        "reference_status": "PENDING_VERIFICATION",
                    }
                ],
            }
        ],
    }
    configured = monitoring_config_from_mapping(mapping)
    path = tmp_path / "monitoring.toml"

    save_monitoring_config(path, configured)
    restored = load_monitoring_config(path)

    assert restored.cameras[0].detector_mode == "bit_match"
    assert restored.cameras[0].bit_match_visible_threshold == pytest.approx(0.57)
    assert restored.cameras[0].bit_match_minimum_matched_bits == 18
    assert restored.cameras[0].draw_detections is True
    assert restored.cameras[0].debug_enabled is True
    assert restored.reference_rescan_interval_s == pytest.approx(300.0)
    assert restored.reference_rescan_confirmation_samples == 3
    assert restored.slots[0].views[0].reference_expected_bits == pattern.expected_bits
    assert restored.slots[0].views[0].reference_corners[2] == (0.35, 0.25)
    assert restored.slots[0].views[0].commissioning_source == "manual"
    assert restored.slots[0].views[0].commissioning_status == "PENDING_VERIFICATION"
    assert monitoring_config_from_mapping({"cameras": [_camera_payload()]}).cameras[
        0
    ].detector_mode == "apriltag"
    assert monitoring_config_from_mapping({"cameras": [_camera_payload()]}).cameras[
        0
    ].draw_detections is False


@pytest.mark.parametrize(
    "webui, message",
    [
        ({"reference_rescan_interval_s": -1}, "reference_rescan_interval_s"),
        ({"reference_rescan_confirmation_samples": 1}, "confirmation_samples"),
    ],
)
def test_reference_rescan_policy_rejects_unsafe_values(webui, message) -> None:
    with pytest.raises(ValueError, match=message):
        monitoring_config_from_mapping({"webui": webui})


def test_camera_scan_returns_normalized_corners_and_expected_pattern(monkeypatch) -> None:
    detection = TagDetection(
        family="tagStandard41h12",
        tag_id=17,
        corners_px=np.array([[20, 80], [80, 80], [80, 20], [20, 20]], dtype=float),
        center_px=np.array([50, 50], dtype=float),
        hamming=0,
        decision_margin=90.0,
        captured_at_s=1.0,
    )

    class FakeDetector:
        def __init__(self, **_options) -> None:
            self.closed = False

        def detect(self, _frame) -> list[TagDetection]:
            return [detection]

        def close(self) -> None:
            self.closed = True

    class FakeSource:
        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            return None

        def read(self):
            return np.zeros((100, 100, 3), dtype=np.uint8), 1.0

    payload = _camera_payload()
    payload["enabled"] = True
    payload["family"] = "tagStandard41h12"
    manager = CameraMonitorManager(monitoring_config_from_mapping({"cameras": [payload]}))
    monkeypatch.setattr(monitoring, "AprilTagDetector", FakeDetector)
    monkeypatch.setattr(monitoring, "make_camera_source", lambda *_args, **_kwargs: FakeSource())

    result = manager.scan_camera("gate-a")

    assert result[0]["tag_id"] == 17
    assert result[0]["corners"] == [[0.2, 0.8], [0.8, 0.8], [0.8, 0.2], [0.2, 0.2]]
    assert result[0]["expected_bits"] == get_expected_pattern(
        "tagStandard41h12", 17
    ).expected_bits
    assert result[0]["total_width"] == 9
    assert result[0]["width_at_border"] == 5


def test_confirmed_periodic_relocation_is_persisted_as_an_active_reference(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(config_path, monitoring_config_from_mapping(_slot_config()))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    pattern = get_expected_pattern(application.manager.config.warehouse.family, 4)
    update = monitoring.ReferenceRelocation(
        camera_id="gate-a",
        slot_id="A01",
        tag_id=4,
        roi=monitoring.ROIRegion(0.4, 0.3, 0.3, 0.4),
        reference_corners=((0.45, 0.60), (0.65, 0.60), (0.65, 0.35), (0.45, 0.35)),
        previous_reference_corners=(),
        reference_family=application.manager.config.warehouse.family,
        reference_expected_bits=pattern.expected_bits,
        detected_at=time.time(),
        evidence_jpeg=b"evidence-jpeg",
    )
    try:
        assert application._apply_reference_relocations((update,)) == 1

        restored = load_monitoring_config(config_path)
        view = restored.slots[0].views[0]
        assert view.roi_x == pytest.approx(0.4)
        assert view.reference_tag_id == 4
        assert view.reference_corners == update.reference_corners
        assert view.commissioning_status == "ACTIVE"
        history = application.reference_relocation_history("gate-a", "A01", 4)
        assert history["total_count"] == 1
        assert history["events"][0]["occurrence_number"] == 1
        assert application.reference_relocation_image(history["events"][0]["id"]) == (
            b"evidence-jpeg"
        )
        assert application._apply_reference_relocations((update,)) == 0
        assert application.reference_relocation_history("gate-a", "A01", 4)[
            "total_count"
        ] == 1
    finally:
        application.close()


def test_camera_scan_inside_manual_roi_returns_full_frame_geometry(monkeypatch) -> None:
    """Commissioning crops detector work but persists full-frame coordinates."""
    observed_shapes: list[tuple[int, ...]] = []
    detection = TagDetection(
        family="tagStandard41h12",
        tag_id=5,
        corners_px=np.array([[10, 40], [40, 40], [40, 10], [10, 10]], dtype=float),
        center_px=np.array([25, 25], dtype=float),
        hamming=0,
        decision_margin=80.0,
        captured_at_s=1.0,
    )

    class FakeDetector:
        def __init__(self, **_options) -> None:
            pass

        def detect(self, packet) -> list[TagDetection]:
            observed_shapes.append(packet.frame_bgr.shape)
            return [detection]

        def close(self) -> None:
            pass

    class FakeSource:
        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None:
            return None

        def read(self):
            return np.zeros((100, 200, 3), dtype=np.uint8), 1.0

    payload = _camera_payload()
    payload.update(enabled=True, family="tagStandard41h12")
    manager = CameraMonitorManager(monitoring_config_from_mapping({"cameras": [payload]}))
    monkeypatch.setattr(monitoring, "AprilTagDetector", FakeDetector)
    monkeypatch.setattr(monitoring, "make_camera_source", lambda *_args, **_kwargs: FakeSource())

    result = manager.scan_camera("gate-a", monitoring.ROIRegion(0.25, 0.25, 0.5, 0.5))

    assert observed_shapes == [(50, 100, 3)]
    assert result[0]["center"] == [0.375, 0.5]
    assert result[0]["corners"] == [
        [0.3, 0.65],
        [0.45, 0.65],
        [0.45, 0.35],
        [0.3, 0.35],
    ]


def test_manual_reference_uses_slot_identity_and_stays_pending(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(_slot_config()),
    )
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    try:
        result = application.manual_camera_reference(
            "gate-a",
            "A01",
            {"x": 0.4, "y": 0.3, "width": 0.1, "height": 0.12},
        )

        assert result["reference_tag_id"] == 4
        assert result["reference_expected_bits"] == get_expected_pattern(
            "tagStandard41h12", 4
        ).expected_bits
        assert result["reference_source"] == "manual"
        assert result["reference_status"] == "PENDING_VERIFICATION"
        assert result["reference_corners"] == [
            [0.4, 0.42],
            [0.5, 0.42],
            [0.5, 0.3],
            [0.4, 0.3],
        ]
        assert result["roi"]["width"] > 0.1
    finally:
        application.close()


def test_manual_reference_preserves_perspective_from_four_operator_corners(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(_slot_config()),
    )
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    try:
        # Deliberately unordered: the server owns AprilTag's BL, BR, TR, TL order.
        result = application.manual_camera_reference(
            "gate-a",
            "A01",
            {
                "corners": [
                    [0.52, 0.31],
                    [0.39, 0.45],
                    [0.54, 0.44],
                    [0.40, 0.30],
                ]
            },
        )

        assert result["reference_corners"] == [
            [0.39, 0.45],
            [0.54, 0.44],
            [0.52, 0.31],
            [0.4, 0.3],
        ]
        assert result["reference_status"] == "PENDING_VERIFICATION"
        assert result["roi"]["x"] < 0.39
        assert result["roi"]["y"] < 0.30
        assert result["roi"]["width"] > 0.15
        assert result["roi"]["height"] > 0.15
    finally:
        application.close()


def test_pending_manual_reference_cannot_vote_until_runtime_verified(
    tmp_path: pathlib.Path,
) -> None:
    pattern = get_expected_pattern("tagStandard41h12", 4)
    config = _slot_config()
    config["cameras"][0]["detector_mode"] = "bit_match"
    config["slots"][0]["views"][0].update(
        {
            "reference_version": 1,
            "reference_family": "tagStandard41h12",
            "reference_tag_id": 4,
            "reference_expected_bits": pattern.expected_bits,
            "reference_corners": [[0.4, 0.42], [0.5, 0.42], [0.5, 0.3], [0.4, 0.3]],
            "reference_source": "manual",
            "reference_status": "PENDING_VERIFICATION",
        }
    )
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    result = TagVisibilityResult(4, 41, 41, 41, 0, 0, 1.0, 1.0, 1.0, True, 0.1)
    try:
        application._record_visibility_cycle(
            application.manager.config.cameras[0],
            (
                SlotVisibilityEvidence(
                    "A01", 4, result, commissioning_status="PENDING_VERIFICATION"
                ),
            ),
            1.0,
            1.0,
            1,
        )
        assert application.slot("A01")["state"] == "PENDING_VERIFICATION"
        assert application.slot("A01")["occupancy_state"] == "UNKNOWN"

        for sequence in range(2, 5):
            application._record_visibility_cycle(
                application.manager.config.cameras[0],
                (
                    SlotVisibilityEvidence(
                        "A01", 4, result, commissioning_status="RUNTIME_VERIFIED"
                    ),
                ),
                float(sequence),
                float(sequence) + 0.01,
                sequence,
            )
        assert application.slot("A01")["state"] == "EMPTY"
        event = application.slot_state_history("A01")["events"][0]
        assert event["diagnostics"]["mode"] == "bit_match"
        assert event["diagnostics"]["matched_bits"] == 41
        assert event["diagnostics"]["required_matched_bits"] == 18
        assert event["diagnostics"]["decision"]["reason"] == "tag_visible_confirmed"
    finally:
        application.close()


def test_confirmed_slot_transitions_are_audited_once_with_camera_evidence(
    tmp_path: pathlib.Path,
    monkeypatch,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    visible = TagDetection(
        family="tagStandard41h12",
        tag_id=4,
        corners_px=np.array([[20, 80], [80, 80], [80, 20], [20, 20]], dtype=float),
        center_px=np.array([50, 50], dtype=float),
        hamming=0,
        decision_margin=90.0,
        captured_at_s=1.0,
    )
    monkeypatch.setattr(
        application.manager,
        "history_evidence_jpeg_for",
        lambda _camera_id: b"frame",
    )
    try:
        for sequence in range(1, 4):
            application._record_cycle(
                camera,
                [visible],
                1.0 + sequence * 0.1,
                sequence,
                100,
                100,
            )
        application._record_cycle(camera, [visible], 1.4, 4, 100, 100)
        assert application.slot_state_history("A01")["total_count"] == 1
        metrics = application.metrics()
        assert metrics["stable_transitions_total"] == 1
        assert metrics["unsafe_empty_transitions"] == 0
        assert metrics["safety_invariants"] == {
            "stable_transitions_total": 1,
            "unsafe_empty_transitions": 0,
        }
        assert metrics["required_camera_ids"] == [camera.camera_id]
        assert metrics["cameras"][0]["enabled"] is True

        with application._warehouse_runtime_lock:  # noqa: SLF001
            previous_runtime = application._warehouse_runtime  # noqa: SLF001
            application._warehouse_runtime = type(previous_runtime)(  # noqa: SLF001
                previous_runtime.registry,
                type(previous_runtime.engine)(previous_runtime.registry),
            )
        for sequence in range(5, 8):
            application._record_cycle(
                camera,
                [visible],
                float(sequence),
                sequence,
                100,
                100,
                float(sequence),
            )
        assert application.slot_state_history("A01")["total_count"] == 1

        application._record_cycle(camera, [], 8.0, 8, 100, 100)
        application._record_cycle(camera, [], 10.1, 9, 100, 100)

        history = application.slot_state_history("A01")

        assert [event["state"] for event in history["events"]] == ["OCCUPIED", "EMPTY"]
        assert all(event["camera_id"] == "gate-a" for event in history["events"])
        assert all(event["has_image"] for event in history["events"])
        assert history["events"][0]["diagnostics"]["mode"] == "apriltag"
        assert history["events"][0]["diagnostics"]["decision"]["reason"] == (
            "tag_missing_confirmed"
        )
        assert history["events"][1]["diagnostics"]["decision_margin"] == 90.0
        assert application.slot_state_history_image(history["events"][0]["id"]) == b"frame"
    finally:
        application.close()


def test_metrics_flag_impossible_empty_transition_as_unsafe(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    observation = SlotObservation("A01", 4, "gate-a", False, None, None, 1.0, 1.0, 1, 0.0)
    impossible_empty = type(
        "ImpossibleEmpty",
        (),
        {
            "stable_state": "EMPTY",
            "reason": "tag_missing_confirmed",
            "source_camera_ids": (),
            "observation_age_ms": 0.0,
        },
    )()
    monkeypatch.setattr(
        application.slot_engine,
        "record",
        lambda *_args, **_kwargs: impossible_empty,
    )
    try:
        application._record_slot_observation(  # noqa: SLF001
            application._warehouse_runtime,  # noqa: SLF001
            application.slot_registry.by_id("A01"),
            camera.camera_id,
            observation,
            healthy_camera_ids=(camera.camera_id,),
        )

        assert application.metrics()["stable_transitions_total"] == 1
        assert application.metrics()["unsafe_empty_transitions"] == 1
    finally:
        application.close()


@pytest.mark.parametrize(
    ("frame_age_ms", "expected_unsafe"),
    [(0.0, 0), (2_000.0, 1), (None, 1), (float("inf"), 1), (float("nan"), 1)],
)
def test_empty_transition_uses_real_finite_frame_age(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    frame_age_ms: object,
    expected_unsafe: int,
) -> None:
    config_path = tmp_path / f"monitoring-{expected_unsafe}-{str(frame_age_ms)}.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    observation = SlotObservation(
        "A01", 4, camera.camera_id, True, 90.0, None, 1.0, 1.0, 1, frame_age_ms
    )
    confirmed_empty = type(
        "ConfirmedEmpty",
        (),
        {
            "stable_state": "EMPTY",
            "reason": "tag_visible_confirmed",
            "source_camera_ids": (camera.camera_id,),
            "observation_age_ms": 0.0,
        },
    )()
    monkeypatch.setattr(
        application.slot_engine, "record", lambda *_args, **_kwargs: confirmed_empty
    )
    try:
        application._record_slot_observation(  # noqa: SLF001
            application._warehouse_runtime,  # noqa: SLF001
            application.slot_registry.by_id("A01"),
            camera.camera_id,
            observation,
            healthy_camera_ids=(camera.camera_id,),
        )
        assert application.metrics()["unsafe_empty_transitions"] == expected_unsafe
    finally:
        application.close()


def test_apriltag_cycle_propagates_monotonic_frame_age(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    detection = TagDetection(
        family="tagStandard41h12",
        tag_id=4,
        corners_px=np.array([[20, 80], [80, 80], [80, 20], [20, 20]], dtype=float),
        center_px=np.array([50, 50], dtype=float),
        hamming=0,
        decision_margin=90.0,
        captured_at_s=9.5,
    )
    observed = []
    monkeypatch.setattr(
        application,
        "_record_slot_observation",
        lambda *_args, **_kwargs: observed.append(_args[3]),
    )
    try:
        application._record_cycle(camera, [detection], 10.0, 1, 100, 100)
        assert observed[0].captured_at == pytest.approx(9.5)
        assert observed[0].processed_at == pytest.approx(10.0)
        assert observed[0].frame_age_ms == pytest.approx(500.0)
    finally:
        application.close()


def test_bit_match_cycle_propagates_monotonic_frame_age(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    config["cameras"][0]["detector_mode"] = "bit_match"
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    result = TagVisibilityResult(4, 41, 41, 41, 0, 0, 1.0, 1.0, 1.0, True, 0.1)
    observed = []
    monkeypatch.setattr(
        application,
        "_record_slot_observation",
        lambda *_args, **_kwargs: observed.append(_args[3]),
    )
    try:
        application._record_visibility_cycle(
            camera,
            (SlotVisibilityEvidence("A01", 4, result),),
            9.0,
            10.0,
            1,
        )
        assert observed[0].captured_at == pytest.approx(9.0)
        assert observed[0].processed_at == pytest.approx(10.0)
        assert observed[0].frame_age_ms == pytest.approx(1_000.0)

        observed.clear()
        application._record_visibility_cycle(
            camera,
            (SlotVisibilityEvidence("A01", 4, result),),
            11.0,
            10.0,
            2,
        )
        assert observed[0].captured_at == pytest.approx(11.0)
        assert observed[0].processed_at == pytest.approx(10.0)
        assert math.isinf(observed[0].frame_age_ms)
    finally:
        application.close()


def test_stale_apriltag_frames_fail_safe_before_state_and_mqtt(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    detection = TagDetection(
        family="tagStandard41h12",
        tag_id=4,
        corners_px=np.array([[20, 80], [80, 80], [80, 20], [20, 20]], dtype=float),
        center_px=np.array([50, 50], dtype=float),
        hamming=0,
        decision_margin=90.0,
        captured_at_s=0.0,
    )
    try:
        for sequence in range(1, 4):
            application._record_cycle(
                camera,
                [detection],
                10.0 + sequence / 10.0,
                sequence,
                100,
                100,
                0.0,
            )

        projected = application.fms_output_status()
        assert application.slot("A01")["state"] == "FAULT"
        assert projected["states"] == ["FAULT"]
        assert projected["state_bits"] == "11"
        assert application.metrics()["unsafe_empty_transitions"] == 0
    finally:
        application.close()


def test_stale_bit_match_frames_fail_safe_before_state_and_mqtt(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    config["cameras"][0]["detector_mode"] = "bit_match"
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    visible = TagVisibilityResult(4, 41, 41, 41, 0, 0, 1.0, 1.0, 1.0, True, 0.1)
    try:
        for sequence in range(1, 4):
            application._record_visibility_cycle(
                camera,
                (SlotVisibilityEvidence("A01", 4, visible),),
                0.0,
                10.0 + sequence / 10.0,
                sequence,
            )

        projected = application.fms_output_status()
        assert application.slot("A01")["state"] == "FAULT"
        assert projected["states"] == ["FAULT"]
        assert projected["state_bits"] == "11"
        assert application.metrics()["unsafe_empty_transitions"] == 0
    finally:
        application.close()


def test_fresh_apriltag_frames_still_publish_empty(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    detection = TagDetection(
        family="tagStandard41h12",
        tag_id=4,
        corners_px=np.array([[20, 80], [80, 80], [80, 20], [20, 20]], dtype=float),
        center_px=np.array([50, 50], dtype=float),
        hamming=0,
        decision_margin=90.0,
        captured_at_s=0.0,
    )
    try:
        for sequence in range(1, 4):
            processed_at = 10.0 + sequence
            application._record_cycle(
                camera,
                [detection],
                processed_at,
                sequence,
                100,
                100,
                processed_at - 0.1,
            )

        projected = application.fms_output_status()
        assert application.slot("A01")["state"] == "EMPTY"
        assert projected["states"] == ["EMPTY"]
        assert projected["state_bits"] == "00"
        assert application.metrics()["unsafe_empty_transitions"] == 0
    finally:
        application.close()


def test_fresh_bit_match_frames_still_publish_empty(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    config["cameras"][0]["detector_mode"] = "bit_match"
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    visible = TagVisibilityResult(4, 41, 41, 41, 0, 0, 1.0, 1.0, 1.0, True, 0.1)
    try:
        for sequence in range(1, 4):
            processed_at = 10.0 + sequence
            application._record_visibility_cycle(
                camera,
                (SlotVisibilityEvidence("A01", 4, visible),),
                processed_at - 0.1,
                processed_at,
                sequence,
            )

        projected = application.fms_output_status()
        assert application.slot("A01")["state"] == "EMPTY"
        assert projected["states"] == ["EMPTY"]
        assert projected["state_bits"] == "00"
        assert application.metrics()["unsafe_empty_transitions"] == 0
    finally:
        application.close()


def test_transition_event_is_independent_of_legacy_history_failure(
    tmp_path: pathlib.Path,
    monkeypatch,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["cameras"][0]["enabled"] = True
    save_monitoring_config(config_path, monitoring_config_from_mapping(config))
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    camera = application.manager.config.cameras[0]
    visible = TagDetection(
        family="tagStandard41h12",
        tag_id=4,
        corners_px=np.array([[20, 80], [80, 80], [80, 20], [20, 20]], dtype=float),
        center_px=np.array([50, 50], dtype=float),
        hamming=0,
        decision_margin=90.0,
        captured_at_s=1.0,
    )
    events = []
    monkeypatch.setattr(
        application.manager,
        "history_evidence_jpeg_for",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("history disk unavailable")),
    )
    monkeypatch.setattr(
        application.event_recorder,
        "record",
        lambda kind, **event: events.append((kind, event)),
    )
    try:
        for sequence in range(1, 5):
            application._record_cycle(
                camera, [visible], 1.0 + sequence * 0.1, sequence, 100, 100
            )
        assert events and events[0][0] == "SLOT_STATE_TRANSITION"
        assert events[0][1]["current_state"] == "EMPTY"
        assert application.metrics()["stable_transitions_total"] == 1
        assert application.metrics()["unsafe_empty_transitions"] == 0
    finally:
        application.close()


def test_public_history_projection_excludes_sensitive_operational_fields(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(_slot_config()),
    )
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    try:
        application.slot_history.record(
            occurred_at=time.time(),
            slot_id="A01",
            tag_id=4,
            state="EMPTY",
            previous_state="OCCUPIED",
            camera_id="gate-a",
            reason="tag_visible_confirmed",
            evidence_jpeg=b"private-facility-image",
            diagnostics={"matched_bits": 30, "required_matched_bits": 25},
        )

        index = application.public_history_index()
        history = application.public_slot_state_history("A01")

        assert index["slots"] == [{"id": "A01", "row": 1, "column": 1}]
        event = history["events"][0]
        assert event == {
            "occurred_at": event["occurred_at"],
            "state": "EMPTY",
            "previous_state": "OCCUPIED",
            "reason": "confirmed",
            "has_image": True,
        }
        serialized = json.dumps({"index": index, "history": history})
        for private_field in (
            "camera_id",
            "tag_id",
            "diagnostics",
            "storage_bytes",
            "max_storage_bytes",
            "gate-a",
            "matched_bits",
            "tag_visible_confirmed",
        ):
            assert private_field not in serialized
    finally:
        application.close()


def test_public_history_does_not_expose_disabled_slots(tmp_path: pathlib.Path) -> None:
    config_path = tmp_path / "monitoring.toml"
    config = _slot_config()
    config["slots"][0]["enabled"] = False
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(config),
    )
    application = WebUiApplication(config_path, "test-token-is-long-enough")
    try:
        assert application.public_history_index()["slots"] == []
        with pytest.raises(ValueError, match="Unknown warehouse slot"):
            application.public_slot_state_history("A01")
    finally:
        application.close()


def test_history_evidence_uses_a_compact_full_scene_jpeg() -> None:
    manager = CameraMonitorManager(
        monitoring_config_from_mapping({"cameras": [_camera_payload()]})
    )
    calls = []

    class Worker:
        def source_jpeg(self, **options):
            calls.append(options)
            return b"compact"

    manager._workers["gate-a"] = Worker()  # noqa: SLF001

    assert manager.history_evidence_jpeg_for("gate-a") == b"compact"
    assert calls == [{"maximum_width": 1280, "quality": 76}]


@pytest.mark.parametrize(
    ("state", "dominant_channel"),
    [("EMPTY", 1), ("OCCUPIED", 2)],
)
def test_history_evidence_draws_the_slot_roi_without_mutating_detector_frame(
    state: str,
    dominant_channel: int,
) -> None:
    worker = monitoring.CameraWorker(
        CameraConfig(camera_id="cam-a", label="Camera A", zone="Kho", source="0"),
        None,
    )
    frame = np.full((180, 320, 3), 20, dtype=np.uint8)
    original = frame.copy()
    worker._latest_frame = (frame, 1.0, 1)  # noqa: SLF001

    jpeg = worker.history_evidence_jpeg(
        roi=(0.2, 0.25, 0.4, 0.5),
        slot_id="R01C01",
        tag_id=5,
        state=state,
    )

    assert jpeg is not None
    decoded = monitoring.cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), 1)
    border = decoded[42:50, 62:70]
    channel_means = border.mean(axis=(0, 1))
    assert channel_means[dominant_channel] == pytest.approx(channel_means.max())
    assert np.array_equal(frame, original)


def test_camera_geometry_status_exposes_only_actionable_slots() -> None:
    result = monitoring._camera_geometry_status(
        (
            {"slot_id": "R01C01", "geometry": {"status": "OK"}},
            {"slot_id": "R01C02", "geometry": {"status": "UNVERIFIABLE"}},
            {"slot_id": "R01C03", "geometry": {"status": "SUSPECT"}},
            {"slot_id": "R01C04", "geometry": {"status": "CHANGED"}},
        )
    )

    assert result["status"] == "CHANGED"
    assert result["slots"] == ["R01C03", "R01C04"]
    assert [alert["status"] for alert in result["alerts"]] == ["SUSPECT", "CHANGED"]


def _camera_payload(camera_id: str = "gate-a") -> dict:
    return {
        "id": camera_id,
        "label": "Cổng A",
        "zone": "Nhập hàng",
        "source": "rtsp://example.invalid/stream1",
        "width": 1280,
        "height": 720,
        "fps": 5,
        "enabled": False,
        "tag_ids": [4, 12],
    }


def _detection(tag_id: int = 4) -> TagDetection:
    return TagDetection(
        family="tag36h11",
        tag_id=tag_id,
        corners_px=np.zeros((4, 2)),
        center_px=np.zeros(2),
        hamming=0,
        decision_margin=88.5,
        captured_at_s=0.0,
    )


def test_debug_detection_summary_reports_tag_pixel_geometry() -> None:
    detection = TagDetection(
        family="tagStandard41h12",
        tag_id=7,
        corners_px=np.array([[10, 20], [30, 20], [30, 50], [10, 50]], dtype=float),
        center_px=np.array([20, 35], dtype=float),
        hamming=0,
        decision_margin=88.5,
        captured_at_s=0.0,
    )

    summary = monitoring._debug_detection_summary(
        detection,
        frame_width=100,
        frame_height=100,
    )

    assert summary == {
        "id": 7,
        "family": "tagStandard41h12",
        "margin": 88.5,
        "hamming": 0,
        "edge_px": 25.0,
        "width_px": 20.0,
        "height_px": 30.0,
        "area_px2": 600.0,
        "coverage_pct": 6.0,
        "center_x_px": 20.0,
        "center_y_px": 35.0,
        "corners_px": [[10.0, 20.0], [30.0, 20.0], [30.0, 50.0], [10.0, 50.0]],
    }


def test_cropped_detector_debug_uses_roi_local_preview_coordinates() -> None:
    packets = []
    cycle_detections = []

    class FakeDetector:
        def detect(self, packet: object) -> list[TagDetection]:
            packets.append(packet)
            return [
                TagDetection(
                    family="tagStandard41h12",
                    tag_id=7,
                    corners_px=np.array(
                        [[10, 10], [30, 10], [30, 30], [10, 30]], dtype=float
                    ),
                    center_px=np.array([20, 20], dtype=float),
                    hamming=0,
                    decision_margin=88.5,
                    captured_at_s=0.0,
                )
            ]

    camera = CameraConfig(
        camera_id="cam-a",
        label="Camera A",
        zone="Kho",
        source="0",
        roi_x=0.25,
        roi_y=0.2,
        roi_width=0.5,
        roi_height=0.5,
    )
    worker = monitoring.CameraWorker(
        camera,
        presence_callback=None,
        cycle_callback=lambda _camera, detections, _at, _sequence, width, height, captured: (
            cycle_detections.append((detections, width, height, captured))
        ),
    )
    worker.add_preview_client(1)

    worker._preview_thread.start()
    try:
        worker._process_one_frame(
            FakeDetector(),
            np.zeros((100, 200, 3), dtype=np.uint8),
            0.0,
            1,
            1.0,
            0.0,
        )
        deadline = time.monotonic() + 1.0
        while worker.snapshot().jpeg_sequence is None and time.monotonic() < deadline:
            time.sleep(0.01)
        snapshot = worker.snapshot()
    finally:
        worker.stop()
        worker.join(timeout=1.0)

    assert packets[0].frame_bgr.shape == (50, 100, 3)
    assert snapshot.jpeg_sequence is not None
    assert (snapshot.frame_width, snapshot.frame_height) == (100, 50)
    assert snapshot.debug_detections[0]["center_x_px"] == 20.0
    assert snapshot.debug_detections[0]["center_y_px"] == 20.0
    assert snapshot.debug_detections[0]["corners_px"] == [
        [10.0, 10.0],
        [30.0, 10.0],
        [30.0, 30.0],
        [10.0, 30.0],
    ]
    translated, source_width, source_height, captured_at = cycle_detections[0]
    assert translated[0].center_px.tolist() == [70.0, 40.0]
    assert (source_width, source_height) == (200, 100)
    assert captured_at == 0.0


def test_preview_encoder_is_async_latest_only_and_keeps_overlay_aligned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_started = threading.Event()
    release_first = threading.Event()
    second_started = threading.Event()
    release_second = threading.Event()
    encoded_values: list[int] = []

    def blocking_encode(
        frame: np.ndarray,
        quality: int = 80,
    ) -> bytes:
        assert quality == 82
        value = int(frame[0, 0, 0])
        encoded_values.append(value)
        if len(encoded_values) == 1:
            first_started.set()
            assert release_first.wait(timeout=1.0)
        else:
            second_started.set()
            assert release_second.wait(timeout=1.0)
        return f"jpeg-{value}".encode()

    class FrameValueDetector:
        def detect(self, packet: object) -> list[TagDetection]:
            value = int(packet.frame_bgr[0, 0, 0])
            return [
                TagDetection(
                    family="tagStandard41h12",
                    tag_id=value,
                    corners_px=np.array(
                        [[1, 1], [11, 1], [11, 11], [1, 11]], dtype=float
                    ),
                    center_px=np.array([6, 6], dtype=float),
                    hamming=0,
                    decision_margin=80.0,
                    captured_at_s=float(value),
                )
            ]

    monkeypatch.setattr(monitoring, "encode_jpeg", blocking_encode)
    worker = monitoring.CameraWorker(
        CameraConfig("cam-a", "Camera A", "Kho", "0"),
        presence_callback=None,
    )
    worker.add_preview_client(1)
    worker._preview_thread.start()
    try:
        worker._process_one_frame(
            FrameValueDetector(), np.full((20, 30, 3), 1, np.uint8), 1.0, 1, 1.0, 1.0
        )
        assert first_started.wait(timeout=1.0)

        worker._process_one_frame(
            FrameValueDetector(), np.full((20, 30, 3), 2, np.uint8), 2.0, 2, 1.0, 2.0
        )
        latest = worker._process_one_frame(
            FrameValueDetector(), np.full((20, 30, 3), 3, np.uint8), 3.0, 3, 1.0, 3.0
        )
        worker._update_snapshot(last_frame_at=99.0)
        assert latest.detected == ({"id": 3, "margin": 80.0},)
        latest_processed_at = latest.last_processed_frame_at

        # The legacy/original profile is deliberately capped at 15 FPS in
        # production. Let its next deadline elapse while the first encode is
        # blocked so this test continues to exercise latest-frame replacement.
        time.sleep(0.08)
        release_first.set()
        assert second_started.wait(timeout=1.0)
        first_preview = worker.snapshot()
        assert encoded_values == [1, 3]
        assert first_preview.jpeg == b"jpeg-1"
        assert first_preview.detected == ({"id": 3, "margin": 80.0},)
        assert first_preview.debug_detections[0]["id"] == 1
        assert first_preview.last_processed_frame_at == latest_processed_at
        assert first_preview.last_frame_at == 99.0
        first_jpeg_sequence = first_preview.jpeg_sequence
        assert first_jpeg_sequence is not None

        release_second.set()
        deadline = time.monotonic() + 1.0
        while worker.snapshot().jpeg == b"jpeg-1" and time.monotonic() < deadline:
            time.sleep(0.01)
        latest_preview = worker.snapshot()
        assert latest_preview.jpeg == b"jpeg-3"
        assert latest_preview.debug_detections[0]["id"] == 3
        assert latest_preview.jpeg_sequence is not None
        assert latest_preview.jpeg_sequence > first_jpeg_sequence

        worker.add_preview_client(-1)
        cleared = worker.snapshot()
        assert cleared.jpeg is None
        assert cleared.jpeg_sequence is None
        assert cleared.jpeg_published_at is None
        assert cleared.debug_detections == ()
        assert (cleared.frame_width, cleared.frame_height) == (0, 0)
    finally:
        release_first.set()
        release_second.set()
        worker.stop()
        worker.join(timeout=1.0)


def test_preview_smooth_profile_resizes_only_encoded_web_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    encoded = threading.Event()
    observed: dict[str, object] = {}

    def capture_encode(frame: np.ndarray, quality: int = 80) -> bytes:
        observed["shape"] = frame.shape
        observed["quality"] = quality
        encoded.set()
        return b"smooth-jpeg"

    monkeypatch.setattr(monitoring, "encode_jpeg", capture_encode)
    worker = monitoring.CameraWorker(
        CameraConfig("cam-a", "Camera A", "Kho", "0"),
        presence_callback=None,
    )
    source_frame = np.zeros((1440, 2560, 3), dtype=np.uint8)
    worker.add_preview_client(1, "smooth")
    worker._preview_thread.start()
    try:
        worker._queue_preview(source_frame, ())
        assert encoded.wait(timeout=1.0)
        snapshot = worker.snapshot("smooth")
        assert snapshot.jpeg == b"smooth-jpeg"
        assert observed == {"shape": (720, 1280, 3), "quality": 72}
        # The source array remains full-resolution for detector/background work.
        assert source_frame.shape == (1440, 2560, 3)
    finally:
        worker.stop()
        worker.join(timeout=1.0)

    assert not worker._preview_thread.is_alive()


def test_external_color_preview_bootstraps_from_latest_gray_frame() -> None:
    encoded = threading.Event()
    observed: dict[str, object] = {}

    def encode(image: np.ndarray, quality: int) -> bytes:
        observed.update(shape=image.shape, quality=quality)
        encoded.set()
        return b"gray-bootstrap"

    worker = monitoring.CameraWorker(
        CameraConfig("cam-a", "Camera A", "Kho", "0"),
        presence_callback=None,
    )
    worker._preview_jpeg_encoder = encode
    worker._use_external_color_preview()
    with worker._frame_ready:
        worker._latest_frame = (
            np.zeros((720, 1280), dtype=np.uint8),
            1.0,
            1,
            worker._connection_generation,
        )
    worker._preview_thread.start()
    try:
        worker.add_preview_client(1, "high")
        assert encoded.wait(timeout=1.0)
        assert worker.snapshot("high").jpeg == b"gray-bootstrap"
        assert observed == {"shape": (720, 1280), "quality": 80}
    finally:
        worker.stop()
        worker.join(timeout=1.0)


def test_rtsp_bgr_worker_feeds_preview_from_its_shared_capture() -> None:
    encoded = threading.Event()
    observed: dict[str, object] = {}

    def encode(image: np.ndarray, quality: int) -> bytes:
        observed.update(shape=image.shape, quality=quality)
        encoded.set()
        return b"shared-capture"

    worker = monitoring.CameraWorker(
        CameraConfig(
            "cam-a",
            "Camera A",
            "Kho",
            "rtsp://camera.invalid/stream1",
            detector_mode="bit_match",
        ),
        presence_callback=None,
    )
    worker._preview_jpeg_encoder = encode
    worker.add_preview_client(1, "high")
    worker._preview_thread.start()
    try:
        worker._offer_shared_capture_frame(np.zeros((1080, 1920, 3), dtype=np.uint8))
        assert encoded.wait(timeout=1.0)
        assert worker.snapshot("high").jpeg == b"shared-capture"
        assert observed == {"shape": (1080, 1920, 3), "quality": 80}
        assert worker._color_preview_capture is None
    finally:
        worker.stop()
        worker.join(timeout=1.0)


def test_preview_profiles_bound_high_and_original_load_to_fifteen_fps() -> None:
    assert monitoring.PREVIEW_PROFILES["high"].maximum_fps == 15.0
    assert monitoring.PREVIEW_PROFILES["original"].maximum_fps == 15.0


def test_preview_rate_limiter_preserves_requested_average_rate() -> None:
    worker = monitoring.CameraWorker(
        CameraConfig("cam-a", "Camera A", "Kho", "0"),
        presence_callback=None,
    )
    profile = monitoring.PREVIEW_PROFILES["smooth"]
    # Fifteen equally spaced source frames should yield ten preview frames,
    # rather than every other frame (7.5 FPS) as with elapsed-time skipping.
    due = [
        worker._preview_frame_is_due("smooth", profile, 100.0 + index / 15.0)
        for index in range(15)
    ]
    assert sum(due) == 10


def test_worker_does_not_encode_preview_without_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    encode_calls = 0

    def unexpected_encode(*_args: object, **_kwargs: object) -> bytes:
        nonlocal encode_calls
        encode_calls += 1
        return b"unexpected"

    class EmptyDetector:
        def detect(self, _packet: object) -> list[TagDetection]:
            return []

    monkeypatch.setattr(monitoring, "encode_jpeg", unexpected_encode)
    worker = monitoring.CameraWorker(
        CameraConfig("cam-a", "Camera A", "Kho", "0"),
        presence_callback=None,
    )
    worker._preview_thread.start()
    try:
        snapshot = worker._process_one_frame(
            EmptyDetector(), np.zeros((20, 30, 3), np.uint8), 1.0, 1, 1.0, 1.0
        )
        time.sleep(0.05)
        assert snapshot.state == "online"
        assert encode_calls == 0
        assert worker.performance()["jpeg_latency_ms"] is None
    finally:
        worker.stop()
        worker.join(timeout=1.0)

    assert not worker._preview_thread.is_alive()


@pytest.mark.parametrize(
    "profile",
    [(2304, 1296), (2688, 1520), (3840, 2160)],
)
def test_camera_config_accepts_high_resolution_profiles(profile: tuple[int, int]) -> None:
    width, height = profile
    config = monitoring_config_from_mapping(
        {
            "cameras": [
                {
                    **_camera_payload(),
                    "resolution_mode": "manual",
                    "width": width,
                    "height": height,
                }
            ]
        }
    )

    assert config.cameras[0].resolution_mode == "manual"
    assert (config.cameras[0].width, config.cameras[0].height) == profile


def test_camera_resolution_defaults_to_automatic_native_mode() -> None:
    config = monitoring_config_from_mapping({"cameras": [_camera_payload()]})

    assert config.cameras[0].resolution_mode == "auto"
    assert (config.cameras[0].width, config.cameras[0].height) == (3840, 2160)


def test_camera_performance_defaults_to_automatic_bounded_work_size() -> None:
    camera = monitoring_config_from_mapping({"cameras": [_camera_payload()]}).cameras[0]

    assert camera.performance_mode == "auto"
    assert camera.detector_max_width == 1280
    assert camera.minimum_working_tag_edge_px == 14.0


def test_manual_camera_performance_policy_round_trips(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "monitoring.toml"
    payload = {
        **_camera_payload(),
        "performance_mode": "manual",
        "detector_max_width": 1920,
        "minimum_working_tag_edge_px": 18.5,
    }

    save_monitoring_config(
        path,
        monitoring_config_from_mapping({"cameras": [payload]}),
    )
    restored = load_monitoring_config(path)
    mapping = monitoring.monitoring_config_to_mapping(restored)

    assert restored.cameras[0].performance_mode == "manual"
    assert restored.cameras[0].detector_max_width == 1920
    assert restored.cameras[0].minimum_working_tag_edge_px == 18.5
    assert mapping["cameras"][0]["performance_mode"] == "manual"
    assert mapping["cameras"][0]["detector_max_width"] == 1920
    assert mapping["cameras"][0]["minimum_working_tag_edge_px"] == 18.5


@pytest.mark.parametrize(
    "field, value",
    [
        ("performance_mode", "turbo"),
        ("detector_max_width", 319),
        ("detector_max_width", 3841),
        ("minimum_working_tag_edge_px", 7.9),
        ("minimum_working_tag_edge_px", 256.1),
    ],
)
def test_camera_performance_policy_rejects_invalid_values(field: str, value: object) -> None:
    payload = _camera_payload()
    payload[field] = value

    with pytest.raises(ValueError, match=field):
        monitoring_config_from_mapping({"cameras": [payload]})


def _slot_config(slot_id: str = "A01") -> dict:
    return {
        "schema_version": 2,
        "warehouse": {"rows": 1, "columns": 1, "start_tag_id": 4},
        "cameras": [_camera_payload()],
        "slots": [
            {
                "id": slot_id,
                "row": 1,
                "column": 1,
                "tag_id": 4,
                "views": [{"camera_id": "gate-a"}],
            }
        ],
    }


class TestMonitoringConfig:
    def test_round_trip_preserves_camera_policy(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "monitoring.toml"
        config = monitoring_config_from_mapping(
            {
                "webui": {
                    "bind": "127.0.0.1",
                    "port": 8080,
                    "camera_frozen_after_s": 30.0,
                    "camera_frozen_difference_threshold": 4.0,
                    "camera_processing_failure_limit": 5,
                    "camera_processing_retry_delay_s": 0.1,
                },
                "cameras": [_camera_payload()],
            }
        )

        save_monitoring_config(path, config)
        restored = load_monitoring_config(path)

        assert restored.camera_frozen_after_s == 30.0
        assert restored.camera_frozen_difference_threshold == 4.0
        assert restored.camera_processing_failure_limit == 5
        assert restored.camera_processing_retry_delay_s == 0.1
        assert restored.cameras[0].zone == "Nhập hàng"
        assert restored.cameras[0].tag_ids == (4, 12)
        assert restored.cameras[0].accepts(4)
        assert restored.cameras[0].accepts(99)

    def test_camera_id_and_tag_ids_are_validated(self) -> None:
        payload = _camera_payload()
        payload["id"] = "not valid"
        with pytest.raises(ValueError, match="camera.id"):
            monitoring_config_from_mapping({"cameras": [payload]})

        payload = _camera_payload()
        payload["tag_ids"] = [4, 4]
        with pytest.raises(ValueError, match="duplicates"):
            monitoring_config_from_mapping({"cameras": [payload]})

        payload = _camera_payload()
        payload["fps"] = 12
        with pytest.raises(ValueError, match="configured presets"):
            monitoring_config_from_mapping({"cameras": [payload]})

        payload = _camera_payload()
        payload["roi"] = {"x": 0.8, "y": 0.0, "width": 0.3, "height": 1.0}
        with pytest.raises(ValueError, match="inside the source frame"):
            monitoring_config_from_mapping({"cameras": [payload]})

    def test_every_camera_accepts_all_tag_ids(self) -> None:
        payload = _camera_payload()
        payload["tag_ids"] = []
        camera = monitoring_config_from_mapping({"cameras": [payload]}).cameras[0]

        assert camera.accepts(4)
        assert camera.detects(4)

        payload["discovery_mode"] = True
        discovery_camera = monitoring_config_from_mapping({"cameras": [payload]}).cameras[0]
        assert discovery_camera.accepts(4)
        assert discovery_camera.detects(4)

    def test_schema_v2_slots_round_trip_and_preserve_camera_source(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        path = tmp_path / "monitoring.toml"
        config = monitoring_config_from_mapping(
            {
                "schema_version": 2,
                "warehouse": {"rows": 1, "columns": 1},
                "cameras": [_camera_payload()],
                "slots": [
                    {
                        "id": "A01",
                        "row": 1,
                        "column": 1,
                        "tag_id": 4,
                        "views": [
                            {
                                "camera_id": "gate-a",
                                "roi_x": 0.1,
                                "roi_y": 0.1,
                                "roi_width": 0.2,
                                "roi_height": 0.2,
                            }
                        ],
                    }
                ],
            }
        )

        save_monitoring_config(path, config)
        restored = load_monitoring_config(path)

        assert restored.schema_version == 2
        assert restored.slots[0].slot_id == "A01"
        assert restored.slots[0].views[0].camera_id == "gate-a"
        assert restored.cameras[0].source == "rtsp://example.invalid/stream1"
        assert restored.cameras[0].accepts(4)

    def test_runtime_health_marks_old_frames_stale(self) -> None:
        assert runtime_state("online", 100.0, stale_after_s=5.0, now=106.0) == "stale"
        assert runtime_state("online", 100.0, stale_after_s=5.0, now=104.0) == "online"

    def test_runtime_health_marks_repeating_fresh_frames_frozen_only_when_enabled(self) -> None:
        health = FrameHealth(difference_threshold=2.0)
        unchanged = np.zeros((48, 64, 3), dtype=np.uint8)
        changed = np.full((48, 64, 3), 255, dtype=np.uint8)

        health.observe(unchanged, sequence=1, observed_at=100.0)
        health.observe(unchanged, sequence=2, observed_at=104.0)
        assert health.last_frame_at == 104.0
        assert health.last_content_change_at == 100.0
        assert (
            runtime_state(
                "online",
                health.last_frame_at,
                stale_after_s=5.0,
                last_content_change_at=health.last_content_change_at,
                frozen_after_s=5.0,
                now=108.0,
            )
            == "frozen"
        )
        assert (
            runtime_state(
                "online",
                health.last_frame_at,
                stale_after_s=5.0,
                last_content_change_at=health.last_content_change_at,
                frozen_after_s=0.0,
                now=108.0,
            )
            == "online"
        )

        health.observe(changed, sequence=3, observed_at=109.0)
        assert health.last_content_change_at == 109.0

    def test_camera_roi_is_normalised_and_converts_to_pixel_bounds(self) -> None:
        payload = _camera_payload()
        payload["roi"] = {"x": 0.1, "y": 0.2, "width": 0.5, "height": 0.4}
        camera = monitoring_config_from_mapping({"cameras": [payload]}).cameras[0]

        assert camera.roi_bounds((720, 1280, 3)) == (128, 144, 768, 432)

    def test_preview_clients_survive_an_roi_configuration_restart(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        created: list[object] = []

        class FakeWorker:
            def __init__(self, config: CameraConfig, *_: object, **__: object) -> None:
                self.config = config
                self.preview_clients = 0
                created.append(self)

            def add_preview_client(self, delta: int) -> None:
                self.preview_clients = max(0, self.preview_clients + delta)

            def start(self) -> None:
                pass

            def stop(self) -> None:
                pass

            def join(self) -> None:
                pass

        monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
        payload = _camera_payload()
        payload["enabled"] = True
        config = monitoring_config_from_mapping({"cameras": [payload]})
        manager = CameraMonitorManager(config)
        manager.start()

        assert manager.add_preview_client("gate-a", 1)
        changed_payload = dict(payload)
        changed_payload["roi"] = {
            "x": 0.1,
            "y": 0.2,
            "width": 0.5,
            "height": 0.4,
        }
        changed_config = monitoring_config_from_mapping(
            {
                "cameras": [changed_payload],
            }
        )
        manager.replace_config(changed_config)

        assert len(created) == 2
        assert created[-1].preview_clients == 1
        manager.close()

    def test_reconfigure_restarts_only_the_changed_camera(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        created: list[object] = []

        class FakeWorker:
            def __init__(self, config: CameraConfig, *_: object, **__: object) -> None:
                self.config = config
                self.started = False
                self.stopped = False
                self.joined = False
                created.append(self)

            def add_preview_client(self, _delta: int) -> None:
                pass

            def start(self) -> None:
                self.started = True

            def stop(self) -> None:
                self.stopped = True

            def join(self) -> None:
                self.joined = True

        monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
        gate_a = _camera_payload("gate-a")
        gate_a["enabled"] = True
        gate_b = _camera_payload("gate-b")
        gate_b["enabled"] = True
        config = monitoring_config_from_mapping({"cameras": [gate_a, gate_b]})
        manager = CameraMonitorManager(config)
        manager.start()
        old_gate_a = manager._workers["gate-a"]
        old_gate_b = manager._workers["gate-b"]

        changed_gate_a = dict(gate_a)
        changed_gate_a["fps"] = 10
        changed_config = monitoring_config_from_mapping(
            {
                "cameras": [changed_gate_a, gate_b],
            }
        )
        manager.replace_config(changed_config)

        assert len(created) == 3
        assert old_gate_a.stopped
        assert old_gate_a.joined
        assert manager._workers["gate-a"] is not old_gate_a
        assert manager._workers["gate-a"].started
        assert manager._workers["gate-b"] is old_gate_b
        assert not old_gate_b.stopped
        assert not old_gate_b.joined
        manager.close()

    def test_enabling_or_disabling_one_camera_keeps_other_workers_running(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        created: list[object] = []

        class FakeWorker:
            def __init__(self, config: CameraConfig, *_: object, **__: object) -> None:
                self.config = config
                self.started = False
                self.stopped = False
                self.joined = False
                created.append(self)

            def add_preview_client(self, _delta: int) -> None:
                pass

            def start(self) -> None:
                self.started = True

            def stop(self) -> None:
                self.stopped = True

            def join(self) -> None:
                self.joined = True

        monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
        gate_a = _camera_payload("gate-a")
        gate_b = _camera_payload("gate-b")
        gate_a["enabled"] = gate_b["enabled"] = True
        config = monitoring_config_from_mapping({"cameras": [gate_a, gate_b]})
        manager = CameraMonitorManager(config)
        manager.start()
        old_gate_a = manager._workers["gate-a"]
        uninterrupted_gate_b = manager._workers["gate-b"]

        disabled_gate_a = {**gate_a, "enabled": False}
        manager.replace_config(
            monitoring_config_from_mapping({"cameras": [disabled_gate_a, gate_b]})
        )

        assert old_gate_a.stopped and old_gate_a.joined
        assert "gate-a" not in manager._workers
        assert manager._workers["gate-b"] is uninterrupted_gate_b
        assert not uninterrupted_gate_b.stopped

        manager.replace_config(config)

        assert manager._workers["gate-b"] is uninterrupted_gate_b
        assert not uninterrupted_gate_b.stopped
        assert manager._workers["gate-a"] is not old_gate_a
        assert manager._workers["gate-a"].started
        manager.close()

    def test_display_preferences_do_not_restart_any_camera_worker(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        created: list[object] = []

        class FakeWorker:
            def __init__(self, config: CameraConfig, *_: object, **__: object) -> None:
                self.config = config
                self.stopped = False
                self.joined = False
                created.append(self)

            def add_preview_client(self, _delta: int) -> None:
                pass

            def start(self) -> None:
                pass

            def stop(self) -> None:
                self.stopped = True

            def join(self) -> None:
                self.joined = True

        monkeypatch.setattr(monitoring, "CameraWorker", FakeWorker)
        gate_a = {**_camera_payload("gate-a"), "enabled": True}
        gate_b = {**_camera_payload("gate-b"), "enabled": True}
        config = monitoring_config_from_mapping({"cameras": [gate_a, gate_b]})
        manager = CameraMonitorManager(config)
        manager.start()
        original_workers = dict(manager._workers)

        changed_gate_a = {
            **gate_a,
            "draw_detections": True,
            "debug_enabled": True,
        }
        manager.replace_config(
            monitoring_config_from_mapping({"cameras": [changed_gate_a, gate_b]})
        )

        assert len(created) == 2
        assert manager._workers == original_workers
        assert all(not worker.stopped and not worker.joined for worker in created)
        saved = {camera.camera_id: camera for camera in manager.config.cameras}
        assert saved["gate-a"].draw_detections is True
        assert saved["gate-a"].debug_enabled is True
        assert saved["gate-b"].draw_detections is False
        manager.close()

    def test_worker_retries_when_initial_camera_open_fails(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        attempts = 0
        reconnected = threading.Event()

        class FakeCamera:
            def __init__(self, **_: object) -> None:
                self.released = threading.Event()

            def __enter__(self):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise RuntimeError("camera was offline at startup")
                reconnected.set()
                return self

            def __exit__(self, *_: object) -> None:
                self.release()

            def __iter__(self):
                yield np.zeros((48, 64, 3), dtype=np.uint8), time.monotonic()
                self.released.wait(timeout=2)

            def release(self) -> None:
                self.released.set()

        monkeypatch.setattr(
            monitoring, "make_camera_source", lambda *_args, **_kwargs: FakeCamera()
        )
        payload = _camera_payload()
        payload["enabled"] = True
        camera = monitoring_config_from_mapping({"cameras": [payload]}).cameras[0]
        worker = monitoring.CameraWorker(
            camera,
            presence_callback=None,
            reconnect_delay_s=0.01,
        )
        capture_thread = threading.Thread(target=worker._capture_frames)
        capture_thread.start()
        try:
            assert reconnected.wait(timeout=1)
            deadline = time.monotonic() + 1
            while worker._latest_frame is None and time.monotonic() < deadline:
                time.sleep(0.005)
            assert worker._latest_frame is not None
            assert attempts >= 2
            assert capture_thread.is_alive()
        finally:
            worker.stop()
            capture_thread.join(timeout=1)
        assert not capture_thread.is_alive()

    def test_worker_shutdown_interrupts_initial_open_retry_wait(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        failed = threading.Event()

        class OfflineCamera:
            def __init__(self, **_: object) -> None:
                pass

            def __enter__(self):
                failed.set()
                raise RuntimeError("camera remains offline")

            def __exit__(self, *_: object) -> None:
                pass

            def release(self) -> None:
                pass

        monkeypatch.setattr(
            monitoring,
            "make_camera_source",
            lambda *_args, **_kwargs: OfflineCamera(),
        )
        payload = _camera_payload()
        payload["enabled"] = True
        camera = monitoring_config_from_mapping({"cameras": [payload]}).cameras[0]
        worker = monitoring.CameraWorker(
            camera,
            presence_callback=None,
            reconnect_delay_s=30.0,
        )
        capture_thread = threading.Thread(target=worker._capture_frames)
        capture_thread.start()
        try:
            assert failed.wait(timeout=1)
        finally:
            worker.stop()
            capture_thread.join(timeout=1)

        assert not capture_thread.is_alive()

    def test_worker_recovers_after_one_processing_failure(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        failed = threading.Event()
        recovered = threading.Event()

        class FakeDetector:
            calls = 0

            def __init__(self, **_: object) -> None:
                pass

            def detect(self, _packet: object) -> list[TagDetection]:
                type(self).calls += 1
                if type(self).calls == 1:
                    failed.set()
                    raise ValueError("bad frame")
                recovered.set()
                return []

        monkeypatch.setattr(monitoring, "AprilTagDetector", FakeDetector)
        payload = _camera_payload()
        payload["enabled"] = True
        camera = monitoring_config_from_mapping({"cameras": [payload]}).cameras[0]
        worker = monitoring.CameraWorker(
            camera,
            presence_callback=None,
            processing_retry_delay_s=0.001,
        )
        connection_generation = worker._begin_connection()
        process_thread = threading.Thread(target=worker._process_frames)
        process_thread.start()
        try:
            with worker._frame_ready:
                worker._latest_frame = (
                    np.zeros((48, 64, 3), dtype=np.uint8),
                    0.0,
                    1,
                    connection_generation,
                )
                worker._frame_ready.notify()
            assert failed.wait(timeout=1)
            assert worker._connection_generation == connection_generation

            with worker._frame_ready:
                worker._latest_frame = (
                    np.zeros((48, 64, 3), dtype=np.uint8),
                    0.1,
                    2,
                    connection_generation,
                )
                worker._frame_ready.notify()
            assert recovered.wait(timeout=1)
            assert process_thread.is_alive()
            snapshot = worker.snapshot()
            assert snapshot.state == "online"
            assert snapshot.consecutive_processing_failures == 0
        finally:
            worker.stop()
            process_thread.join(timeout=1)
        assert not process_thread.is_alive()

    def test_worker_closes_replaced_and_final_detector(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        lifecycle: list[tuple[str, tuple[int, float]]] = []
        processed = threading.Event()

        class FakeDetector:
            def __init__(self, *, threads: int, quad_decimate: float, **_: object) -> None:
                self.settings = (threads, quad_decimate)
                self.closed = False
                lifecycle.append(("create", self.settings))

            def detect(self, _packet: object) -> list[TagDetection]:
                processed.set()
                return []

            def close(self) -> None:
                if self.closed:
                    return
                self.closed = True
                lifecycle.append(("close", self.settings))

        monkeypatch.setattr(monitoring, "AprilTagDetector", FakeDetector)
        payload = _camera_payload()
        payload["enabled"] = True
        camera = monitoring_config_from_mapping({"cameras": [payload]}).cameras[0]
        worker = monitoring.CameraWorker(camera, presence_callback=None)
        requested = iter(((1, 1.0), (2, 2.0)))
        current = (2, 2.0)

        def detector_configuration() -> tuple[int, float]:
            nonlocal current
            current = next(requested, current)
            return current

        monkeypatch.setattr(worker, "_detector_configuration", detector_configuration)
        connection_generation = worker._begin_connection()
        process_thread = threading.Thread(target=worker._process_frames)
        process_thread.start()
        try:
            with worker._frame_ready:
                worker._latest_frame = (
                    np.zeros((48, 64, 3), dtype=np.uint8),
                    0.0,
                    1,
                    connection_generation,
                )
                worker._frame_ready.notify()
            assert processed.wait(timeout=1)
        finally:
            worker.stop()
            process_thread.join(timeout=1)

        assert not process_thread.is_alive()
        assert lifecycle == [
            ("create", (1, 1.0)),
            ("create", (2, 2.0)),
            ("close", (1, 1.0)),
            ("close", (2, 2.0)),
        ]

    def test_detection_calls_presence_for_every_tag(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        callbacks: list[str] = []

        class FakeDetector:
            def detect(self, _packet: object) -> list[TagDetection]:
                return [_detection()]

        payload = _camera_payload()
        payload["tag_ids"] = []
        payload["discovery_mode"] = True
        camera = monitoring_config_from_mapping({"cameras": [payload]}).cameras[0]
        worker = monitoring.CameraWorker(
            camera,
            presence_callback=lambda *_: callbacks.append("presence"),
        )

        snapshot = worker._process_one_frame(
            FakeDetector(),
            np.zeros((48, 64, 3), dtype=np.uint8),
            0.0,
            1,
            1.0,
            0.0,
        )

        assert snapshot.detected == ({"id": 4, "margin": 88.5},)
        assert callbacks == ["presence"]

    def test_warehouse_grid_generates_ids_and_persists_manual_corrections(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        path = tmp_path / "monitoring.toml"
        config = monitoring_config_from_mapping(
            {
                "warehouse": {
                    "rows": 2,
                    "columns": 3,
                    "start_tag_id": 10,
                    "cells": [{"row": 1, "column": 2, "tag_id": 99}],
                },
            }
        )

        assert config.warehouse.tag_ids() == (10, 99, 12, 13, 14, 15)
        save_monitoring_config(path, config)
        restored = load_monitoring_config(path)

        assert restored.warehouse.rows == 2
        assert restored.warehouse.tag_ids() == (10, 99, 12, 13, 14, 15)

    def test_warehouse_grid_rejects_duplicate_final_tag_ids(self) -> None:
        with pytest.raises(ValueError, match="must be unique"):
            monitoring_config_from_mapping(
                {
                    "warehouse": {
                        "rows": 1,
                        "columns": 2,
                        "start_tag_id": 10,
                        "cells": [{"row": 1, "column": 1, "tag_id": 11}],
                    },
                }
            )

    def test_warehouse_family_persists_name_and_exposes_catalog(
        self, tmp_path: pathlib.Path
    ) -> None:
        path = tmp_path / "monitoring.toml"
        config = monitoring_config_from_mapping(
            {
                "warehouse": {
                    "name": "Kho A",
                    "family": "tag16h5",
                    "rows": 5,
                    "columns": 6,
                    "start_tag_id": 0,
                }
            }
        )

        save_monitoring_config(path, config)
        restored = load_monitoring_config(path)
        payload = monitoring.monitoring_config_to_mapping(restored)

        assert restored.warehouse.name == "Kho A"
        assert restored.warehouse.family == "tag16h5"
        assert restored.warehouse.tag_ids() == tuple(range(30))
        family = next(item for item in payload["tag_families"] if item["name"] == "tag16h5")
        assert family == {
            "name": "tag16h5",
            "id_count": 30,
            "maximum_id": 29,
            "grid_limit": 30,
        }

    @pytest.mark.parametrize("rows, columns", [(51, 1), (1, 1000)])
    def test_warehouse_dimensions_are_limited_by_total_cells(
        self, rows: int, columns: int
    ) -> None:
        config = monitoring_config_from_mapping(
            {
                "warehouse": {
                    "family": "tagStandard41h12",
                    "rows": rows,
                    "columns": columns,
                    "start_tag_id": 0,
                }
            }
        )

        assert config.warehouse.rows == rows
        assert config.warehouse.columns == columns
        assert len(config.warehouse.tag_ids()) == rows * columns

    @pytest.mark.parametrize(
        "warehouse, message",
        [
            (
                {"family": "tag16h5", "rows": 1, "columns": 31, "start_tag_id": 0},
                "maximum of 30 editable positions",
            ),
            (
                {"family": "tag16h5", "rows": 5, "columns": 6, "start_tag_id": 1},
                "valid IDs are 0 to 29",
            ),
            (
                {
                    "family": "tag16h5",
                    "rows": 1,
                    "columns": 1,
                    "start_tag_id": 0,
                    "cells": [{"row": 1, "column": 1, "tag_id": 30}],
                },
                "between 0 and 29",
            ),
        ],
    )
    def test_warehouse_family_rejects_out_of_range_grid_and_ids(
        self, warehouse: dict, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            monitoring_config_from_mapping({"warehouse": warehouse})


class TestTagPresenceIndex:
    def test_continuous_presence_is_reported_for_every_frame(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clock = [0.0]
        monkeypatch.setattr(slot_observer.time, "time", lambda: clock[0])
        index = TagPresenceIndex(3.0, [4])
        warehouse = monitoring.WarehouseConfig(rows=1, columns=1, start_tag_id=4)
        camera = CameraConfig(
            camera_id="gate-a",
            label="Cá»•ng A",
            zone="Nháº­p hÃ ng",
            source="rtsp://example.invalid/stream1",
            tag_ids=(4,),
        )
        worker = monitoring.CameraWorker(
            camera,
            presence_callback=lambda _camera, detection: index.observe(detection),
        )

        for second in range(21):
            clock[0] = float(second)
            worker._report_observations([_detection()])
            assert index._seen_at[4] == float(second)
            assert index.warehouse_snapshot(warehouse, [camera], {"gate-a": "online"})[
                "matrix"
            ] == [["EMPTY"]]

    def test_missing_tag_is_occupied_only_while_camera_is_healthy(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clock = [0.0]
        monkeypatch.setattr(slot_observer.time, "time", lambda: clock[0])
        index = TagPresenceIndex(3.0, [4])
        warehouse = monitoring.WarehouseConfig(rows=1, columns=1, start_tag_id=4)
        camera = CameraConfig(
            camera_id="gate-a",
            label="Cá»•ng A",
            zone="Nháº­p hÃ ng",
            source="rtsp://example.invalid/stream1",
            tag_ids=(4,),
        )
        index.observe(_detection())

        clock[0] = 4.0
        assert index.warehouse_snapshot(warehouse, [camera], {"gate-a": "online"})["matrix"] == [
            ["OCCUPIED"]
        ]
        for unhealthy_state in ("stale", "frozen"):
            clock[0] = 1.0
            assert index.warehouse_snapshot(
                warehouse,
                [camera],
                {"gate-a": unhealthy_state},
            )["matrix"] == [["FAULT"]]

    def test_reconfigure_removes_state_for_deleted_warehouse_ids(self) -> None:
        index = TagPresenceIndex(3.0, [4])
        index.observe(
            TagDetection(
                family="tag36h11",
                tag_id=4,
                corners_px=np.zeros((4, 2)),
                center_px=np.zeros(2),
                hamming=0,
                decision_margin=88.5,
                captured_at_s=0.0,
            )
        )
        index.configure(3.0, [12, 99])
        warehouse = monitoring.WarehouseConfig(rows=1, columns=1, start_tag_id=4)
        camera = CameraConfig(
            camera_id="gate-a",
            label="Cổng A",
            zone="Nhập hàng",
            source="rtsp://example.invalid/stream1",
            tag_ids=(4,),
        )

        status = index.warehouse_snapshot(warehouse, [camera], {"gate-a": "online"})
        assert status["matrix"] == [["UNKNOWN"]]

    def test_warehouse_marks_missing_relevant_cameras_as_fault(self) -> None:
        index = TagPresenceIndex(3.0, [4])
        warehouse = monitoring.WarehouseConfig(rows=1, columns=1, start_tag_id=4)
        camera = CameraConfig(
            camera_id="gate-a",
            label="Cổng A",
            zone="Nhập hàng",
            source="rtsp://example.invalid/stream1",
            tag_ids=(4,),
        )

        status = index.warehouse_snapshot(warehouse, [camera], {"gate-a": "stale"})
        assert status["matrix"] == [["FAULT"]]


class TestWebUi:
    def test_saving_config_while_all_active_views_are_unavailable_keeps_fault(
        self, tmp_path: pathlib.Path, monkeypatch
    ) -> None:
        """A config save must not revive historical EMPTY/OCCUPIED during an outage."""
        config_path = tmp_path / "monitoring.toml"
        pattern = get_expected_pattern("tagStandard41h12", 4)
        config = _slot_config()
        config["cameras"][0].update({"enabled": True, "detector_mode": "bit_match"})
        config["slots"][0]["views"][0].update(
            {
                "reference_version": 1,
                "reference_family": "tagStandard41h12",
                "reference_tag_id": 4,
                "reference_expected_bits": pattern.expected_bits,
                "reference_corners": [[0.1, 0.8], [0.3, 0.8], [0.3, 0.6], [0.1, 0.6]],
                "reference_source": "scan",
                "reference_status": "ACTIVE",
            }
        )
        save_monitoring_config(config_path, monitoring_config_from_mapping(config))
        application = WebUiApplication(config_path, "test-token-is-long-enough")
        try:
            # This mirrors the live supervisor: the proven view loses its only camera.
            application._record_health_transition(  # noqa: SLF001
                "gate-a", "online", "error", "stream ended", 1.0
            )
            assert application.slot("A01")["state"] == "FAULT"

            # The real camera monitor still says error when an administrator saves a change.
            monkeypatch.setattr(
                application.manager,
                "status",
                lambda: [
                    {
                        "id": "gate-a",
                        "label": "Cổng A",
                        "enabled": True,
                        "state": "error",
                        "geometry_alerts": [],
                    }
                ],
            )
            application.save_cameras({"slots": config["slots"]})

            assert application.slot("A01")["state"] == "FAULT"
            assert application.fms_output_status()["states"] == ["FAULT"]
        finally:
            application.close()

    def test_disconnected_assigned_camera_blocks_missing_votes_from_survivors(
        self, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        mapping = {
            "schema_version": 2,
            "warehouse": {"rows": 1, "columns": 1, "start_tag_id": 4},
            "cameras": [
                {**_camera_payload("gate-a"), "enabled": True},
                {**_camera_payload("gate-b"), "enabled": True},
            ],
            "slots": [
                {
                    "id": "A01",
                    "row": 1,
                    "column": 1,
                    "tag_id": 4,
                    "views": [
                        {"camera_id": "gate-a"},
                        {"camera_id": "gate-b"},
                    ],
                }
            ],
        }
        save_monitoring_config(config_path, monitoring_config_from_mapping(mapping))
        application = WebUiApplication(config_path, "test-token-is-long-enough")
        camera_a = application.manager.config.cameras[0]
        camera_b = application.manager.config.cameras[1]
        try:
            visible = TagDetection(
                family="tagStandard41h12",
                tag_id=4,
                corners_px=np.array([[10, 30], [30, 30], [30, 10], [10, 10]], dtype=float),
                center_px=np.array([20, 20], dtype=float),
                hamming=0,
                decision_margin=80.0,
                captured_at_s=1.0,
            )
            # Merely assigning gate-b does not make it a trusted observer.
            application._camera_runtime_states.update(  # noqa: SLF001
                {"gate-a": "online", "gate-b": "reconnecting"}
            )
            application._record_health_transition(  # noqa: SLF001
                "gate-b", "online", "reconnecting", "stream ended", 0.0
            )
            assert application.slot("A01")["state"] == "UNKNOWN"

            # After gate-b has seen the expected ID once while healthy, its
            # later disconnect becomes relevant to this slot's safety quorum.
            application._camera_runtime_states["gate-b"] = "online"  # noqa: SLF001
            application._record_cycle(camera_b, [visible], 1.0, 1, 100, 100)  # noqa: SLF001
            application._record_cycle(camera_b, [visible], 2.0, 2, 100, 100)  # noqa: SLF001
            application._record_health_transition(  # noqa: SLF001
                "gate-b", "online", "reconnecting", "stream ended", 3.0
            )
            for sequence in range(4, 9):
                application._record_cycle(  # noqa: SLF001
                    camera_a, [], float(sequence), sequence, 100, 100
                )

            assert application.slot("A01")["state"] == "FAULT"

            application._record_cycle(  # noqa: SLF001
                camera_a, [visible], 9.0, 9, 100, 100, 9.0
            )
            application._record_cycle(  # noqa: SLF001
                camera_a, [visible], 10.0, 10, 100, 100, 10.0
            )
            assert application.slot("A01")["state"] == "EMPTY"
        finally:
            application.close()

    def test_mjpeg_stream_sends_each_jpeg_sequence_once(self) -> None:
        snapshots = [
            CameraSnapshot(
                b"jpeg-one",
                (),
                10.0,
                1.0,
                "online",
                None,
                jpeg_sequence=41,
            ),
            CameraSnapshot(
                b"jpeg-one",
                (),
                11.0,
                1.0,
                "online",
                None,
                jpeg_sequence=41,
            ),
            CameraSnapshot(
                b"jpeg-two",
                (),
                11.0,
                1.0,
                "online",
                None,
                jpeg_sequence=42,
            ),
        ]
        preview_client_deltas: list[int] = []

        class StreamApplication:
            @staticmethod
            def authorized(_cookie: str | None) -> bool:
                return True

            @staticmethod
            def add_preview_client(_camera_id: str, delta: int) -> bool:
                preview_client_deltas.append(delta)
                return True

            @staticmethod
            def snapshot_for(_camera_id: str) -> CameraSnapshot | None:
                return snapshots.pop(0) if snapshots else None

        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(StreamApplication()),  # type: ignore[arg-type]
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(
                f"http://127.0.0.1:{server.server_port}/api/cameras/cam-a/stream.mjpg",
                timeout=3,
            ) as response:
                body = response.read()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        assert body.count(b"Content-Type: image/jpeg") == 2
        assert body.count(b"jpeg-one") == 1
        assert body.count(b"jpeg-two") == 1
        assert preview_client_deltas == [1, -1]

    def test_mjpeg_stream_forwards_requested_preview_quality(self) -> None:
        calls: list[tuple[str, object]] = []
        snapshots = [
            CameraSnapshot(
                b"smooth-jpeg",
                (),
                10.0,
                1.0,
                "online",
                None,
                jpeg_sequence=51,
            )
        ]

        class StreamApplication:
            @staticmethod
            def authorized(_cookie: str | None) -> bool:
                return True

            @staticmethod
            def add_preview_client(
                _camera_id: str,
                delta: int,
                preview_profile: str,
            ) -> bool:
                calls.append(("client", (delta, preview_profile)))
                return True

            @staticmethod
            def snapshot_for(
                _camera_id: str,
                preview_profile: str,
            ) -> CameraSnapshot | None:
                calls.append(("snapshot", preview_profile))
                return snapshots.pop(0) if snapshots else None

        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(StreamApplication()),  # type: ignore[arg-type]
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(
                f"http://127.0.0.1:{server.server_port}"
                "/api/cameras/cam-a/stream.mjpg?quality=smooth",
                timeout=3,
            ) as response:
                body = response.read()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        assert b"smooth-jpeg" in body
        assert calls == [
            ("client", (1, "smooth")),
            ("snapshot", "smooth"),
            ("snapshot", "smooth"),
            ("client", (-1, "smooth")),
        ]

    def test_record_cycle_checks_every_duplicate_detection_within_tag_roi(
        self, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        payload = _slot_config()
        payload["cameras"][0]["enabled"] = True
        payload["slots"][0]["views"][0].update(
            {"roi_x": 0.5, "roi_y": 0.0, "roi_width": 0.5, "roi_height": 1.0}
        )
        save_monitoring_config(config_path, monitoring_config_from_mapping(payload))
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        outside_roi = TagDetection(
            family="tag36h11",
            tag_id=4,
            corners_px=np.array([[5, 5], [15, 5], [15, 15], [5, 15]], dtype=float),
            center_px=np.array([10, 10], dtype=float),
            hamming=0,
            decision_margin=40.0,
            captured_at_s=1.0,
        )
        inside_roi = TagDetection(
            family="tag36h11",
            tag_id=4,
            corners_px=np.array([[70, 30], [90, 30], [90, 50], [70, 50]], dtype=float),
            center_px=np.array([80, 40], dtype=float),
            hamming=0,
            decision_margin=91.0,
            captured_at_s=2.0,
        )
        try:
            application._record_cycle(
                application.manager.config.cameras[0],
                [outside_roi, inside_roi],
                processed_at=3.0,
                sequence=1,
                frame_width=100,
                frame_height=100,
            )

            observation = application.slot_engine._evidence["A01"]["gate-a"]  # noqa: SLF001
            assert observation.visible
            assert observation.decision_margin == 91.0
            assert observation.pixel_size == 20.0
            assert observation.captured_at == 2.0
        finally:
            application.close()

    def test_record_cycle_indexes_each_detection_tag_id_once(
        self, tmp_path: pathlib.Path
    ) -> None:
        class CountingDetection:
            def __init__(self, tag_id: int) -> None:
                self._tag_id = tag_id
                self.tag_id_reads = 0

            @property
            def tag_id(self) -> int:
                self.tag_id_reads += 1
                return self._tag_id

        slot_count = 12
        config_path = tmp_path / "monitoring.toml"
        payload = {
            "schema_version": 2,
            "warehouse": {"rows": 1, "columns": slot_count, "start_tag_id": 0},
            "cameras": [_camera_payload()],
            "slots": [
                {
                    "id": f"A{column:02d}",
                    "row": 1,
                    "column": column,
                    "tag_id": column - 1,
                    "views": [{"camera_id": "gate-a"}],
                }
                for column in range(1, slot_count + 1)
            ],
        }
        save_monitoring_config(config_path, monitoring_config_from_mapping(payload))
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        detections = [CountingDetection(100 + index) for index in range(slot_count)]
        try:
            application._record_cycle(  # type: ignore[arg-type]
                application.manager.config.cameras[0], detections, 1.0, 1
            )

            assert sum(detection.tag_id_reads for detection in detections) == len(detections)
        finally:
            application.close()

    def test_warehouse_status_reports_age_for_each_confirmed_occupancy_state(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        save_monitoring_config(config_path, monitoring_config_from_mapping(_slot_config()))
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        try:
            for sequence in range(1, 4):
                processed_at = 9.0 + sequence
                application.slot_engine.record(
                    SlotObservation(
                        "A01",
                        4,
                        "gate-a",
                        True,
                        80.0,
                        20.0,
                        processed_at,
                        processed_at,
                        sequence,
                        0.0,
                    ),
                    healthy_camera_ids=("gate-a",),
                )

            monkeypatch.setattr(
                "tunglam_apriltag.web.application.time.monotonic", lambda: 20.5
            )
            status = application._warehouse_status([])
            assert status["matrix"] == [["EMPTY"]]
            assert status["state_age_s"] == [[pytest.approx(8.5)]]

            application.slot_engine.record(
                SlotObservation(
                    "A01", 4, "gate-a", False, None, None, 14.0, 14.0, 4, 0.0
                ),
                healthy_camera_ids=("gate-a",),
            )
            candidate_status = application._warehouse_status([])
            assert candidate_status["matrix"] == [["EMPTY"]]
            assert candidate_status["state_age_s"] == [[pytest.approx(8.5)]]

            application.slot_engine.record(
                SlotObservation(
                    "A01", 4, "gate-a", False, None, None, 17.0, 17.0, 5, 0.0
                ),
                healthy_camera_ids=("gate-a",),
            )
            occupied_status = application._warehouse_status([])
            assert occupied_status["matrix"] == [["OCCUPIED"]]
            assert occupied_status["state_age_s"] == [[pytest.approx(3.5)]]
        finally:
            application.close()

    def test_saving_warehouse_family_updates_every_camera(self, tmp_path: pathlib.Path) -> None:
        config_path = tmp_path / "monitoring.toml"
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        try:
            saved = application.save_cameras(
                {
                    "cameras": [_camera_payload("gate-a"), _camera_payload("gate-b")],
                    "warehouse": {
                        "name": "Kho B",
                        "family": "tag36h11",
                        "rows": 1,
                        "columns": 2,
                        "start_tag_id": 0,
                    },
                }
            )

            assert saved["warehouse"]["name"] == "Kho B"
            assert saved["warehouse"]["family"] == "tag36h11"
            assert {camera["family"] for camera in saved["cameras"]} == {"tag36h11"}
            assert {camera.family for camera in application.manager.config.cameras} == {"tag36h11"}
        finally:
            application.close()

    def test_saving_warehouse_layout_rebuilds_slots_and_preserves_existing_assignments(
        self, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        initial = _slot_config()
        save_monitoring_config(config_path, monitoring_config_from_mapping(initial))
        application = WebUiApplication(config_path, "test-token-is-long-enough")
        try:
            saved = application.save_cameras(
                {
                    "warehouse": {
                        "name": "Kho mở rộng",
                        "family": "tagStandard41h12",
                        "rows": 1,
                        "columns": 2,
                        "start_tag_id": 4,
                        "cells": [],
                    }
                }
            )

            assert saved["warehouse"]["name"] == "Kho mở rộng"
            assert saved["warehouse"]["rows"] == 1
            assert saved["warehouse"]["columns"] == 2
            assert [slot["tag_id"] for slot in saved["slots"]] == [4, 5]
            assert [
                view["camera_id"] for view in saved["slots"][0]["views"]
            ] == ["gate-a"]
            assert saved["slots"][1]["id"] == "R01C02"

            restored = load_monitoring_config(config_path)
            assert restored.warehouse.name == "Kho mở rộng"
            assert len(restored.slots) == 2
        finally:
            application.close()

    def test_warehouse_expansion_assigns_unused_ids_when_old_overrides_conflict(
        self, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        initial = _slot_config()
        initial["warehouse"] = {
            "name": "Kho cũ",
            "family": "tagStandard41h12",
            "rows": 1,
            "columns": 1,
            "start_tag_id": 1,
            "cells": [{"row": 1, "column": 1, "tag_id": 1}],
        }
        save_monitoring_config(config_path, monitoring_config_from_mapping(initial))
        application = WebUiApplication(config_path, "test-token-is-long-enough")
        try:
            saved = application.save_cameras(
                {
                    "warehouse": {
                        "name": "Kho mới",
                        "family": "tagStandard41h12",
                        "rows": 1,
                        "columns": 2,
                        "start_tag_id": 1,
                        "cells": [{"row": 1, "column": 1, "tag_id": 1}],
                    }
                }
            )

            assert [slot["tag_id"] for slot in saved["slots"]] == [1, 2]
        finally:
            application.close()

    def test_warehouse_edit_moves_scanned_camera_views_with_the_same_tag_id(
        self, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        pattern = get_expected_pattern("tagStandard41h12", 4)
        mapping = {
            "schema_version": 2,
            "warehouse": {
                "name": "Kho",
                "family": "tagStandard41h12",
                "rows": 1,
                "columns": 2,
                "start_tag_id": 4,
            },
            "cameras": [_camera_payload()],
            "slots": [
                {
                    "id": "A01",
                    "row": 1,
                    "column": 1,
                    "tag_id": 4,
                    "views": [
                        {
                            "camera_id": "gate-a",
                            "roi_x": 0.1,
                            "roi_width": 0.2,
                            "reference_version": 1,
                            "reference_family": "tagStandard41h12",
                            "reference_tag_id": 4,
                            "reference_expected_bits": pattern.expected_bits,
                            "reference_corners": [
                                [0.1, 0.2],
                                [0.2, 0.2],
                                [0.2, 0.1],
                                [0.1, 0.1],
                            ],
                            "reference_source": "scan",
                            "reference_status": "ACTIVE",
                        }
                    ],
                },
                {
                    "id": "A02",
                    "row": 1,
                    "column": 2,
                    "tag_id": 5,
                    "views": [
                        {"camera_id": "gate-a", "roi_x": 0.6, "roi_width": 0.2}
                    ],
                },
            ],
        }
        save_monitoring_config(config_path, monitoring_config_from_mapping(mapping))
        application = WebUiApplication(config_path, "test-token-is-long-enough")
        try:
            swapped = application.save_cameras(
                {
                    "warehouse": {
                        "name": "Kho",
                        "family": "tagStandard41h12",
                        "rows": 1,
                        "columns": 2,
                        "start_tag_id": 4,
                        "cells": [
                            {"row": 1, "column": 1, "tag_id": 5},
                            {"row": 1, "column": 2, "tag_id": 4},
                        ],
                    }
                }
            )

            assert [slot["tag_id"] for slot in swapped["slots"]] == [5, 4]
            assert swapped["slots"][0]["views"][0]["roi_x"] == pytest.approx(0.6)
            assert swapped["slots"][1]["views"][0]["roi_x"] == pytest.approx(0.1)
            assert swapped["slots"][1]["views"][0]["reference_tag_id"] == 4
            assert swapped["slots"][1]["views"][0]["reference_status"] == "ACTIVE"

            changed = application.save_cameras(
                {
                    "warehouse": {
                        "name": "Kho",
                        "family": "tagStandard41h12",
                        "rows": 1,
                        "columns": 2,
                        "start_tag_id": 5,
                        "cells": [],
                    }
                }
            )
            assert [slot["tag_id"] for slot in changed["slots"]] == [5, 6]
            assert changed["slots"][0]["views"][0]["roi_x"] == pytest.approx(0.6)
            assert changed["slots"][1]["views"] == []
        finally:
            application.close()

    def test_warehouse_runtime_swap_is_atomic(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        save_monitoring_config(
            config_path,
            monitoring_config_from_mapping(_slot_config()),
        )
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        runtime = application._warehouse_runtime  # noqa: SLF001 - atomic swap regression
        entered = threading.Barrier(2)
        release = threading.Event()
        errors: list[Exception] = []
        original = runtime.registry.views_for_camera

        def blocked_views(camera_id: str):
            views = original(camera_id)
            entered.wait(timeout=1)
            assert release.wait(timeout=1)
            return views

        monkeypatch.setattr(runtime.registry, "views_for_camera", blocked_views)

        def record_cycle() -> None:
            try:
                application._record_cycle(application.manager.config.cameras[0], [], 1.0, 1)
            except Exception as exc:  # pragma: no cover - assertion below captures the thread error
                errors.append(exc)

        worker = threading.Thread(target=record_cycle)
        worker.start()
        try:
            entered.wait(timeout=1)
            application.save_cameras({"slots": _slot_config("B01")["slots"]})
            release.set()
            worker.join(timeout=1)

            assert not errors
            assert not worker.is_alive()
            assert application.slot("A01") is None
            assert application.slot("B01") is not None
            assert application.slot_engine.registry is application.slot_registry
        finally:
            release.set()
            worker.join(timeout=1)
            application.close()

    def test_slot_config_change_does_not_restart_unchanged_workers(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        save_monitoring_config(
            config_path,
            monitoring_config_from_mapping(_slot_config()),
        )
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        updates: list[object] = []
        restarts: list[object] = []
        monkeypatch.setattr(application.manager, "update_config", updates.append)
        monkeypatch.setattr(application.manager, "replace_config", restarts.append)
        try:
            application.save_cameras({"slots": _slot_config("B01")["slots"]})

            assert len(updates) == 1
            assert restarts == []
        finally:
            application.close()

    def test_schema_v2_slots_can_be_saved_through_api(self, tmp_path: pathlib.Path) -> None:
        config_path = tmp_path / "monitoring.toml"
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        try:
            saved = application.save_cameras(
                {
                    "cameras": [_camera_payload()],
                    "warehouse": {"rows": 1, "columns": 1, "start_tag_id": 4},
                    "slots": [
                        {
                            "id": "A01",
                            "row": 1,
                            "column": 1,
                            "tag_id": 4,
                            "views": [
                                {
                                    "camera_id": "gate-a",
                                    "roi_x": 0.1,
                                    "roi_y": 0.1,
                                    "roi_width": 0.2,
                                    "roi_height": 0.2,
                                }
                            ],
                        }
                    ],
                }
            )

            assert saved["schema_version"] == 2
            assert saved["slots"][0]["views"][0]["roi_width"] == 0.2
            assert load_monitoring_config(config_path).slots[0].slot_id == "A01"
            assert application.slot("A01")["cameras"] == ["gate-a"]
        finally:
            application.close()

    def test_slot_detail_exposes_per_camera_observation_health(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        """Operators must see which assigned camera can actually prove one slot."""
        config_path = tmp_path / "monitoring.toml"
        mapping = {
            "schema_version": 2,
            "warehouse": {"rows": 1, "columns": 1, "start_tag_id": 4},
            "cameras": [
                {**_camera_payload("gate-a"), "enabled": True},
                {**_camera_payload("gate-b"), "enabled": True},
            ],
            "slots": [
                {
                    "id": "A01",
                    "row": 1,
                    "column": 1,
                    "tag_id": 4,
                    "views": [{"camera_id": "gate-a"}, {"camera_id": "gate-b"}],
                }
            ],
        }
        save_monitoring_config(config_path, monitoring_config_from_mapping(mapping))
        application = WebUiApplication(config_path, "test-token-is-long-enough")
        try:
            monkeypatch.setattr(
                application.manager,
                "status",
                lambda: [
                    {"id": "gate-a", "label": "Gate A", "state": "online"},
                    {
                        "id": "gate-b",
                        "label": "Gate B",
                        "state": "reconnecting",
                        "error": "stream ended",
                    },
                ],
            )

            detail = application.slot("A01")

            assert detail is not None
            assert detail["camera_views"] == [
                {
                    "camera_id": "gate-a",
                    "label": "Gate A",
                    "status": "UNVERIFIED",
                    "reason": "view_not_yet_proven",
                },
                {
                    "camera_id": "gate-b",
                    "label": "Gate B",
                    "status": "UNAVAILABLE",
                    "reason": "reconnecting",
                },
            ]
        finally:
            application.close()

    def test_slot_detail_shows_current_missing_evidence_before_unverified_history(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        """A camera with a fresh negative vote must be visible as that vote in the UI."""
        config_path = tmp_path / "monitoring.toml"
        mapping = {
            "schema_version": 2,
            "warehouse": {"rows": 1, "columns": 1, "start_tag_id": 4},
            "cameras": [{**_camera_payload("gate-a"), "enabled": True}],
            "slots": [
                {
                    "id": "A01",
                    "row": 1,
                    "column": 1,
                    "tag_id": 4,
                    "views": [{"camera_id": "gate-a"}],
                }
            ],
        }
        save_monitoring_config(config_path, monitoring_config_from_mapping(mapping))
        application = WebUiApplication(config_path, "test-token-is-long-enough")
        try:
            monkeypatch.setattr(
                application.manager,
                "status",
                lambda: [{"id": "gate-a", "label": "Gate A", "state": "online"}],
            )
            observed_at = time.monotonic()
            application.slot_engine.record(
                SlotObservation(
                    "A01",
                    4,
                    "gate-a",
                    False,
                    None,
                    None,
                    observed_at,
                    observed_at,
                    1,
                    0.0,
                ),
                healthy_camera_ids=("gate-a",),
            )

            detail = application.slot("A01")

            assert detail is not None
            assert detail["camera_views"][0]["status"] == "MISSING"
            assert detail["camera_views"][0]["reason"] == "tag_missing"
        finally:
            application.close()

    def test_metrics_excludes_camera_source(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        save_monitoring_config(
            config_path,
            monitoring_config_from_mapping(_slot_config()),
        )
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        try:
            legacy_status = application.manager.status()[0]
            legacy_status["source"] = "rtsp://admin:secret@example.invalid/stream"
            for key in (
                "capture_fps",
                "processing_fps",
                "detector_latency_ms",
                "pipeline_latency_ms",
                "jpeg_latency_ms",
                "captured_frames",
                "processed_frames",
                "skipped_frames",
                "frame_bytes",
                "recognition_pixel_format",
                "recognition_transport_reason",
                "recognition_transport_mib_s",
                "preview_clients",
                "configured_fps",
            ):
                legacy_status.pop(key, None)
            monkeypatch.setattr(application.manager, "status", lambda: [legacy_status])

            metrics = application.metrics()

            assert "uptime_s" in metrics
            assert "source" not in json.dumps(metrics)
            camera_metrics = metrics["cameras"][0]
            assert camera_metrics["state"] == "disabled"
            assert camera_metrics["capture_fps"] is None
            assert camera_metrics["processing_fps"] == 0.0
            assert camera_metrics["detector_latency_ms"] is None
            assert camera_metrics["pipeline_latency_ms"] is None
            assert camera_metrics["jpeg_latency_ms"] is None
            assert camera_metrics["captured_frames"] == 0
            assert camera_metrics["processed_frames"] == 0
            assert camera_metrics["skipped_frames"] == 0
            assert camera_metrics["frame_bytes"] == 0
            assert camera_metrics["recognition_pixel_format"] == "bgr24"
            assert camera_metrics["recognition_transport_reason"] is None
            assert camera_metrics["recognition_transport_mib_s"] == 0.0
            assert camera_metrics["preview_clients"] == 0
            assert camera_metrics["configured_fps"] is None
        finally:
            application.close()

    def test_metrics_exposes_only_redacted_event_recorder_counters(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        save_monitoring_config(config_path, monitoring_config_from_mapping(_slot_config()))
        application = WebUiApplication(config_path, "test-token-is-long-enough")
        try:
            monkeypatch.setattr(
                application.event_recorder,
                "summary",
                lambda: {
                    "enabled": True,
                    "accepted": 4,
                    "persisted": 3,
                    "dropped_queue_full": 2,
                    "writer_failures": 1,
                    "latest": {"token": "must-not-leak"},
                    "path": "/private/event-recorder.jsonl",
                },
            )
            assert application.metrics()["event_recorder"] == {
                "enabled": True,
                "accepted": 4,
                "persisted": 3,
                "dropped_queue_full": 2,
                "writer_failures": 1,
            }
        finally:
            application.close()

    def test_metrics_forwards_camera_pipeline_performance(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        save_monitoring_config(
            config_path,
            monitoring_config_from_mapping(_slot_config()),
        )
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
        )
        try:
            camera_status = application.manager.status()[0]
            performance = {
                "capture_fps": 24.8,
                "processing_fps": 14.9,
                "capture_fps_sample": 26.7,
                "processing_fps_sample": 15.8,
                "detector_latency_ms": 18.25,
                "pipeline_latency_ms": 21.5,
                "jpeg_latency_ms": 3.75,
                "captured_frames": 1200,
                "processed_frames": 750,
                "skipped_frames": 450,
                "frame_bytes": 8_294_400,
                "recognition_pixel_format": "gray8",
                "recognition_transport_reason": "linux_bit_match_auto",
                "recognition_transport_mib_s": 42.715,
                "preview_clients": 2,
                "configured_fps": 25,
            }
            camera_status.update(performance)
            camera_status["source"] = "rtsp://admin:secret@example.invalid/stream"
            monkeypatch.setattr(application.manager, "status", lambda: [camera_status])

            metrics = application.metrics()

            assert "secret" not in json.dumps(metrics)
            assert {
                key: metrics["cameras"][0][key] for key in performance
            } == performance
        finally:
            application.close()

    def test_page_exposes_camera_operations(self) -> None:
        assert 'id="cameraZone"' in PAGE
        assert 'id="cameraDirectory"' in PAGE
        assert 'id="detailPreview"' in PAGE
        assert 'id="warehouseForm"' in PAGE
        assert 'id="slotHistorySlot"' in PAGE
        assert 'id="slotHistoryList"' in PAGE
        assert 'id="roiReset"' in PAGE
        assert 'id="roiSetup"' in PAGE
        assert 'id="roiFinish"' in PAGE
        assert 'id="cameraDrawDetections"' in PAGE
        assert 'id="cameraDebugEnabled"' in PAGE
        assert 'id="cameraDetectorMode"' in PAGE
        assert 'id="cameraBitMatchMinimumBits"' in PAGE
        assert 'id="roiSlotAssignment"' in PAGE
        assert 'id="roiAssignmentEditor"' in PAGE
        assert '<script type="module" src="/assets/app.js"></script>' in PAGE
        assert "onclick=" not in PAGE
        assert "<style" not in PAGE

        asset = load_asset("camera-detail.js")
        assert asset is not None
        source, content_type = asset
        javascript = source.decode("utf-8")
        assert "applyRoiAssignments" in javascript
        assert "assignSelectedRoi" in javascript
        assert "reference_expected_bits" in javascript
        assert "renderMatcherDebug" in javascript
        assert content_type == "text/javascript; charset=utf-8"
        assert "export class CameraDetail" in javascript
        assert 'this.mode = "idle"' in javascript
        assert 'this.mode = "selecting"' in javascript
        assert "/snapshot.jpg" in javascript
        assert "pointerdown" in javascript
        assert "draftRoi" in javascript
        assert "this.resetButton.hidden = !selecting" in javascript
        assert javascript.count('this.setupButton.addEventListener("click"') == 1
        assert javascript.count('this.resetButton.addEventListener("click"') == 1

        tag_sample = load_asset("apriltag-sample-tagStandard41h12.png")
        assert tag_sample is not None
        assert tag_sample[1] == "image/png"

        stream_asset = load_asset("camera-stream.js")
        assert stream_asset is not None
        stream_source = stream_asset[0].decode("utf-8")
        assert "/stream.mjpg" in stream_source
        assert "activeByHost" in stream_source

        warehouse_asset = load_asset("warehouse.js")
        assert warehouse_asset is not None
        warehouse_source = warehouse_asset[0].decode("utf-8")
        assert "/history?" in warehouse_source
        assert "/api/slot-history/" in warehouse_source
        assert 'image.loading = "lazy"' in warehouse_source

        overlay_asset = load_asset("detection-overlay.js")
        assert overlay_asset is not None
        assert "renderDetectionOverlay" in overlay_asset[0].decode("utf-8")

        overview_asset = load_asset("overview-camera-view.js")
        assert overview_asset is not None
        assert "export class OverviewCameraView" in overview_asset[0].decode("utf-8")

    def test_authenticated_config_save_restarts_empty_worker_set(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        config_path = tmp_path / "monitoring.toml"
        application = WebUiApplication(
            config_path,
            "test-token-is-long-enough",
            camera_admin_token="camera-admin-token-is-separate",
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(application))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"
        try:
            with pytest.raises(HTTPError) as error:
                urlopen(f"{base_url}/api/status", timeout=3)
            assert error.value.code == 401

            login = Request(
                f"{base_url}/api/auth/login",
                data=json.dumps({"token": "test-token-is-long-enough"}).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urlopen(login, timeout=3) as response:
                cookie = response.headers["Set-Cookie"].split(";", 1)[0]

            save_payload = json.dumps(
                {
                    "cameras": [_camera_payload()],
                    "warehouse": {
                        "rows": 1,
                        "columns": 2,
                        "start_tag_id": 4,
                        "cells": [{"row": 1, "column": 2, "tag_id": 12}],
                    },
                }
            ).encode()
            unauthorized_save = Request(
                f"{base_url}/api/config",
                data=save_payload,
                headers={"Content-Type": "application/json", "Cookie": cookie},
            )
            with pytest.raises(HTTPError) as error:
                urlopen(unauthorized_save, timeout=3)
            assert error.value.code == 403

            locked_debug = Request(
                f"{base_url}/api/cameras/gate-a/debug",
                headers={"Cookie": cookie},
            )
            with pytest.raises(HTTPError) as error:
                urlopen(locked_debug, timeout=3)
            assert error.value.code == 403

            camera_login = Request(
                f"{base_url}/api/auth/camera/login",
                data=json.dumps({"token": "camera-admin-token-is-separate"}).encode(),
                headers={"Content-Type": "application/json", "Cookie": cookie},
            )
            with urlopen(camera_login, timeout=3) as response:
                camera_cookie = response.headers["Set-Cookie"].split(";", 1)[0]

            save = Request(
                f"{base_url}/api/config",
                data=save_payload,
                headers={
                    "Content-Type": "application/json",
                    "Cookie": f"{cookie}; {camera_cookie}",
                },
            )
            with urlopen(save, timeout=3) as response:
                saved = json.loads(response.read())

            assert saved["cameras"][0]["zone"] == "Nhập hàng"
            assert saved["cameras"][0]["source"].startswith("rtsp://")
            assert load_monitoring_config(config_path).cameras[0].tag_ids == (4, 12)

            debug = Request(
                f"{base_url}/api/cameras/gate-a/debug",
                headers={"Cookie": f"{cookie}; {camera_cookie}"},
            )
            with urlopen(debug, timeout=3) as response:
                debug_body = json.loads(response.read())
            assert debug_body == {
                "camera_id": "gate-a",
                "frame_width": 3840,
                "frame_height": 2160,
                "has_frame": False,
                "last_processed_frame_at": None,
                "detections": [],
                "detection_mode": "apriltag",
                "performance_mode": "auto",
                "decode_backend": None,
                "decode_fallback_reason": None,
                "detector_backend": None,
                "effective_detector_threads": 0,
                "effective_detector_width": 0,
                "effective_detector_height": 0,
                "effective_quad_decimate": 1.0,
                "detector_scale": 0.0,
                "adaptive_state": "disabled",
                "adaptive_reason": "camera_disabled",
            }

            redacted_config = Request(
                f"{base_url}/api/config",
                headers={"Cookie": cookie},
            )
            with urlopen(redacted_config, timeout=3) as response:
                redacted = json.loads(response.read())
            assert set(redacted) == {
                "schema_version",
                "tag_families",
                "warehouse",
                "cameras",
                "slots",
            }
            assert set(redacted["cameras"][0]) == {
                "id",
                "label",
                "zone",
                "resolution_mode",
                "width",
                "height",
                "fps",
                "enabled",
            }
            assert "webui" not in redacted
            assert "integration" not in redacted
            assert "source" not in redacted["cameras"][0]
            assert "roi" not in redacted["cameras"][0]
            assert "debug_enabled" not in redacted["cameras"][0]
            for slot in redacted["slots"]:
                assert all(set(view) == {"camera_id"} for view in slot["views"])

            output = Request(
                f"{base_url}/api/v1/tags/status",
                headers={"X-Output-Token": "test-token-is-long-enough"},
            )
            with pytest.raises(HTTPError) as removed_output:
                urlopen(output, timeout=3)
            assert removed_output.value.code == 404

            stream = Request(
                f"{base_url}/api/cameras/gate-a/stream.mjpg",
                headers={"Cookie": cookie},
            )
            with pytest.raises(HTTPError) as error:
                urlopen(stream, timeout=3)
            assert error.value.code == 404

            with urlopen(f"{base_url}/assets/company-logo.png", timeout=3) as response:
                assert response.headers["Content-Type"] == "image/png"
                assert response.read(8).startswith(b"\x89PNG")

            with urlopen(f"{base_url}/assets/camera-detail.js", timeout=3) as response:
                assert response.headers["Content-Type"] == ("text/javascript; charset=utf-8")
                assert b"export class CameraDetail" in response.read()

            with urlopen(f"{base_url}/assets/camera-access.js", timeout=3) as response:
                assert response.headers["Content-Type"] == ("text/javascript; charset=utf-8")
                assert b"export class CameraAccess" in response.read()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            application.close()


def test_multi_roi_parse_and_detector_rois() -> None:
    """A camera with explicit ``rois`` uses them instead of the legacy ROI."""
    config = monitoring_config_from_mapping(
        {
            "schema_version": 1,
            "cameras": [
                {
                    "id": "multi",
                    "label": "Multi",
                    "zone": "Kho",
                    "source": "rtsp://example.invalid/stream1",
                    "width": 1280,
                    "height": 720,
                    "fps": 5,
                    "enabled": False,
                    "rois": [
                        {"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.25},
                        {"x": 0.6, "y": 0.5, "width": 0.2, "height": 0.2},
                    ],
                }
            ],
        }
    )
    camera = config.cameras[0]
    assert len(camera.rois) == 2
    assert camera.detector_rois()[0].x == 0.1
    assert camera.detector_rois()[1].width == 0.2
    assert camera.detector_roi_area() == pytest.approx(0.3 * 0.25 + 0.2 * 0.2)


def test_multi_roi_bounds_and_translation() -> None:
    """Detector ROIs produce correct pixel bounds and are stable."""
    camera = CameraConfig(
        camera_id="multi",
        label="Multi",
        zone="Kho",
        source="0",
        rois=(
            monitoring.ROIRegion(0.1, 0.2, 0.3, 0.25),
            monitoring.ROIRegion(0.6, 0.5, 0.2, 0.2),
        ),
    )
    x0, y0, x1, y1 = camera.detector_rois()[0].bounds((100, 200))
    assert x0 == 20
    assert y0 == 20
    assert x1 == 80
    assert y1 == 45
    # Empty rois falls back to full frame.
    full = CameraConfig(camera_id="f", label="F", zone="Z", source="0")
    assert len(full.detector_rois()) == 1
    assert full.detector_rois()[0].width == 1.0
    assert full.detector_roi_area() == 1.0


def test_scan_endpoint_requires_camera_admin_and_extracts_id() -> None:
    """POST /api/cameras/<id>/scan is guarded and parses the camera id."""
    from tunglam_apriltag.web.http import make_handler

    class ScanApp:
        def authorized(self, _cookie: str | None) -> bool:
            return True

        def camera_authorized(self, _cookie: str | None) -> bool:
            return True

        def camera_login(self, token: object, ip: str) -> str:
            del token, ip
            return "sess"

        def camera_cookie_header(self, _sid: str, *, clear: bool = False) -> str:
            return "Set-Cookie: cam=1"

        def scan_camera(self, camera_id: str) -> list[dict[str, object]]:
            assert camera_id == "gate-a"
            return [{"tag_id": 5, "center": [0.5, 0.5]}]

    app = ScanApp()  # type: ignore[arg-type]
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        request = Request(
            f"{base_url}/api/cameras/gate-a/scan",
            data=b"{}",
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Cookie": "cam=1",
            },
        )
        with urlopen(request, timeout=5) as response:
            assert response.status == 200
            body = json.loads(response.read())
            assert body["detections"][0]["tag_id"] == 5
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
