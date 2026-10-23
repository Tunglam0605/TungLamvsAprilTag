"""Operator-triggered, diagnostic-only qualification sample capture."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

from tunglam_apriltag.camera.manager import MonitoringConfig
from tunglam_apriltag.camera.models import CameraSnapshot
from tunglam_apriltag.qualification.image_quality import assess_image_quality
from tunglam_apriltag.qualification.manifest import read_manifest
from tunglam_apriltag.qualification.models import (
    GroundTruthState,
    PredictionState,
    RecognitionSample,
)
from tunglam_apriltag.qualification.recorder import QualificationRecorder


class QualificationCaptureError(ValueError):
    """A deliberate capture could not safely be recorded."""


class LiveQualificationCommissioning:
    """Capture an explicitly-labelled current snapshot without touching runtime state."""

    def __init__(
        self,
        config_provider: Callable[[], MonitoringConfig],
        snapshot_provider: Callable[[str], CameraSnapshot | None],
        slot_state_provider: Callable[[str], dict[str, object] | None],
        dataset_dir: str | Path,
        *,
        enabled: bool = False,
        freshness_limit_s: float = 2.0,
        clock: Callable[[], float] = time.time,
        capture_callback: Callable[[RecognitionSample], None] | None = None,
    ) -> None:
        if freshness_limit_s <= 0:
            raise ValueError("freshness_limit_s must be positive")
        self._config_provider = config_provider
        self._snapshot_provider = snapshot_provider
        self._slot_state_provider = slot_state_provider
        self.dataset_dir = Path(dataset_dir).resolve()
        self.enabled = bool(enabled)
        self.freshness_limit_s = float(freshness_limit_s)
        self._clock = clock
        self._capture_callback = capture_callback
        self._recorder = QualificationRecorder(self.dataset_dir)

    def status(self) -> dict[str, object]:
        """Return a safe, path-redacted commissioning status."""
        samples = []
        manifest = self.dataset_dir / "manifest.jsonl"
        if manifest.is_file():
            try:
                samples = list(read_manifest(self.dataset_dir))
            except (OSError, ValueError):
                # A diagnostic status request must not expose local filesystem errors.
                samples = []
        last = samples[-1] if samples else None
        return {
            "enabled": self.enabled,
            "dataset": "qualification/live",
            "sample_count": len(samples),
            "last_sample": (
                {
                    "camera_id": last.camera_id,
                    "slot_id": last.slot_id,
                    "timestamp": last.timestamp,
                    "image_path": last.image_path,
                }
                if last is not None
                else None
            ),
        }

    def capture(self, payload: dict[str, object]) -> dict[str, object]:
        if not self.enabled:
            raise QualificationCaptureError("Live qualification commissioning is disabled")
        if not isinstance(payload, dict):
            raise QualificationCaptureError("Capture payload must be an object")
        camera_id = self._bounded_text(payload.get("camera_id"), "camera_id", 40, required=True)
        slot_id = self._bounded_text(payload.get("slot_id"), "slot_id", 80, required=True)
        ground_truth = self._ground_truth(payload.get("ground_truth"))
        scenario = self._bounded_text(payload.get("scenario"), "scenario", 160)
        notes = self._bounded_text(payload.get("notes"), "notes", 1000)
        config = self._config_provider()
        camera = next((item for item in config.cameras if item.camera_id == camera_id), None)
        if camera is None or not camera.enabled:
            raise QualificationCaptureError("Unknown or disabled camera")
        slot = next((item for item in config.slots if item.slot_id == slot_id), None)
        if slot is None or not slot.enabled:
            raise QualificationCaptureError("Unknown or disabled warehouse slot")
        view = next((item for item in slot.views if item.camera_id == camera_id), None)
        if view is None:
            raise QualificationCaptureError("Warehouse slot is not assigned to this camera")
        snapshot = self._snapshot_provider(camera_id)
        if snapshot is None or not snapshot.jpeg:
            raise QualificationCaptureError("No current camera frame is available")
        frame_time = snapshot.last_processed_frame_at or snapshot.last_frame_at
        now = self._clock()
        if (
            frame_time is None
            or frame_time > now + 1.0
            or now - frame_time > self.freshness_limit_s
        ):
            raise QualificationCaptureError("Current camera frame is stale")
        frame = cv2.imdecode(np.frombuffer(snapshot.jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None or frame.size == 0:
            raise QualificationCaptureError("Current camera JPEG could not be decoded")
        x0 = min(frame.shape[1] - 1, max(0, round(view.roi_x * frame.shape[1])))
        y0 = min(frame.shape[0] - 1, max(0, round(view.roi_y * frame.shape[0])))
        x1 = min(frame.shape[1], max(x0 + 1, round((view.roi_x + view.roi_width) * frame.shape[1])))
        y1 = min(
            frame.shape[0],
            max(y0 + 1, round((view.roi_y + view.roi_height) * frame.shape[0])),
        )
        roi = frame[y0:y1, x0:x1]
        quality = assess_image_quality(roi)  # Frozen-content detection intentionally remains off.
        evidence = self._evidence(
            snapshot.detected, slot.tag_id, view, frame.shape[1], frame.shape[0]
        )
        slot_state = self._slot_state_provider(slot_id) or {}
        prediction = self._prediction(slot_state.get("occupancy_state"))
        geometry = evidence.get("geometry")
        sample = RecognitionSample(
            camera_id=camera_id,
            slot_id=slot_id,
            timestamp=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            ground_truth=ground_truth,
            prediction=prediction,
            expected_tag_id=slot.tag_id,
            detected_tag_id=evidence.get("id"),
            decision_margin=self._number(evidence.get("margin")),
            hamming=self._integer(evidence.get("hamming")),
            readable_bits=self._integer(evidence.get("readable_bits")),
            matched_bits=self._integer(evidence.get("matched_bits")),
            mismatched_bits=self._integer(evidence.get("mismatched_bits")),
            visibility_score=self._number(evidence.get("tag_visibility_percent")),
            contrast_quality=self._number(evidence.get("contrast_percent")),
            sharpness_quality=self._number(evidence.get("sharpness_percent")),
            geometry_status=(geometry.get("status") if isinstance(geometry, dict) else None),
            geometry_metadata=geometry if isinstance(geometry, dict) else None,
            notes=notes,
            scenario=scenario,
            image_quality_status=quality.status.value,
            image_quality_metrics=quality.metrics_dict(),
            image_quality_reasons=quality.reasons,
            capture_metadata={
                "jpeg_sequence": snapshot.jpeg_sequence,
                "frame_timestamp": frame_time,
                "frame_age_ms": round((now - frame_time) * 1000.0, 1),
                "frame_width": int(frame.shape[1]),
                "frame_height": int(frame.shape[0]),
                "roi": {
                    "x": view.roi_x,
                    "y": view.roi_y,
                    "width": view.roi_width,
                    "height": view.roi_height,
                    "pixel_bounds": [x0, y0, x1, y1],
                },
                "image_context": "full_frame_with_roi_quality",
            },
        )
        saved = self._recorder.record_frame(sample, frame, ".jpg")
        if self._capture_callback is not None:
            try:
                self._capture_callback(saved)
            except Exception:
                # Qualification persistence has completed; observers remain optional.
                pass
        return {
            "sample_id": Path(saved.image_path or "").stem,
            "image_path": saved.image_path,
            "timestamp": saved.timestamp,
            "image_quality": quality.to_dict(),
            "prediction": saved.prediction.value,
        }

    @staticmethod
    def _bounded_text(
        value: object, name: str, maximum: int, *, required: bool = False
    ) -> str | None:
        if value is None and not required:
            return None
        if not isinstance(value, str) or (required and not value.strip()):
            message = (
                f"{name} must be a non-empty string" if required else f"{name} must be a string"
            )
            raise QualificationCaptureError(message)
        value = value.strip()
        if len(value) > maximum:
            raise QualificationCaptureError(f"{name} must be at most {maximum} characters")
        return value or None

    @staticmethod
    def _ground_truth(value: object) -> GroundTruthState:
        try:
            if not isinstance(value, str):
                raise ValueError()
            return GroundTruthState(value)
        except ValueError as exc:
            raise QualificationCaptureError(
                "ground_truth must be EMPTY, OCCUPIED, or UNKNOWN"
            ) from exc

    @staticmethod
    def _prediction(value: object) -> PredictionState:
        return PredictionState(value) if value in {"EMPTY", "OCCUPIED"} else PredictionState.UNKNOWN

    @staticmethod
    def _number(value: object) -> float | None:
        return float(value) if isinstance(value, (int, float)) else None

    @staticmethod
    def _integer(value: object) -> int | None:
        return int(value) if isinstance(value, (int, float)) else None

    @staticmethod
    def _evidence(
        detections: tuple[dict[str, Any], ...],
        expected: int,
        view: object,
        width: int,
        height: int,
    ) -> dict[str, Any]:
        candidates = [item for item in detections if item.get("id") == expected]
        for item in candidates:
            x, y = item.get("center_x_px"), item.get("center_y_px")
            if (
                isinstance(x, (int, float))
                and isinstance(y, (int, float))
                and not view.contains(x, y, width, height)
            ):
                continue
            return dict(item)
        return dict(candidates[0]) if candidates else {}

