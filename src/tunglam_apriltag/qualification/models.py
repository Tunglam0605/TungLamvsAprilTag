"""Stable, file-friendly contracts for offline recognition qualification."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

SCHEMA_VERSION = 2


class GroundTruthState(str, Enum):
    EMPTY = "EMPTY"
    OCCUPIED = "OCCUPIED"
    UNKNOWN = "UNKNOWN"


class PredictionState(str, Enum):
    EMPTY = "EMPTY"
    OCCUPIED = "OCCUPIED"
    UNKNOWN = "UNKNOWN"
    FAULT = "FAULT"


@dataclass(frozen=True)
class RecognitionSample:
    """One immutable labeled observation. Paths are dataset-relative only."""

    camera_id: str
    slot_id: str
    timestamp: str
    ground_truth: GroundTruthState
    prediction: PredictionState = PredictionState.UNKNOWN
    image_path: str | None = None
    expected_tag_id: int | None = None
    detected_tag_id: int | None = None
    decision_margin: float | None = None
    hamming: int | None = None
    readable_bits: int | None = None
    matched_bits: int | None = None
    mismatched_bits: int | None = None
    visibility_score: float | None = None
    contrast_quality: float | None = None
    sharpness_quality: float | None = None
    geometry_status: str | None = None
    geometry_metadata: dict[str, Any] | None = None
    latency_ms: float | None = None
    notes: str | None = None
    scenario: str | None = None
    # Added in schema v2; v1 records load with these fields absent/None.
    image_quality_status: str | None = None
    image_quality_metrics: dict[str, float] | None = None
    image_quality_reasons: tuple[str, ...] | None = None
    capture_metadata: dict[str, Any] | None = None
    schema_version: int = SCHEMA_VERSION
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["ground_truth"] = self.ground_truth.value
        value["prediction"] = self.prediction.value
        return value

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> RecognitionSample:
        version = value.get("schema_version", 1)
        if version not in {1, SCHEMA_VERSION}:
            raise ValueError(f"unsupported schema_version {value.get('schema_version')!r}")
        required = ("camera_id", "slot_id", "timestamp", "ground_truth")
        missing = [name for name in required if not value.get(name)]
        if missing:
            raise ValueError(f"missing required fields: {', '.join(missing)}")
        known = {item.name for item in __import__("dataclasses").fields(cls)}
        payload = {key: val for key, val in value.items() if key in known}
        payload["schema_version"] = version
        payload["extra"] = {
            **value.get("extra", {}),
            **{key: val for key, val in value.items() if key not in known},
        }
        try:
            payload["ground_truth"] = GroundTruthState(payload["ground_truth"])
            payload["prediction"] = PredictionState(payload.get("prediction", "UNKNOWN"))
        except ValueError as exc:
            raise ValueError(f"invalid state: {exc}") from exc
        if payload.get("image_quality_reasons") is not None:
            payload["image_quality_reasons"] = tuple(payload["image_quality_reasons"])
        return cls(**payload)

