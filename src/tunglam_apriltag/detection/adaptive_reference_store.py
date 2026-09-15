"""Durable, geometry-bound storage for trusted adaptive empty references."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import threading
from pathlib import Path
from typing import Any

from tunglam_apriltag.detection.partial_tag_matcher import AdaptiveEmptyReferenceSnapshot


@dataclasses.dataclass(frozen=True)
class AdaptiveReferenceKey:
    """All immutable facts that must match before a reference can be restored."""

    camera_id: str
    slot_id: str
    tag_id: int
    family: str
    expected_bits: str
    reference_corners: tuple[tuple[float, float], ...]
    roi: tuple[float, float, float, float]
    canonical_size: int

    def identifier(self) -> str:
        payload = json.dumps(self.as_mapping(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def as_mapping(self) -> dict[str, Any]:
        return {
            "camera_id": self.camera_id,
            "slot_id": self.slot_id,
            "tag_id": self.tag_id,
            "family": self.family,
            "expected_bits": self.expected_bits,
            "reference_corners": [list(point) for point in self.reference_corners],
            "roi": list(self.roi),
            "canonical_size": self.canonical_size,
        }


class AdaptiveReferenceStore:
    """Small atomic JSON cache; invalid cache content always fails closed."""

    _SCHEMA_VERSION = 1

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._references = self._read()

    def load(self, key: AdaptiveReferenceKey) -> AdaptiveEmptyReferenceSnapshot | None:
        with self._lock:
            raw = self._references.get(key.identifier())
        if not isinstance(raw, dict) or raw.get("key") != key.as_mapping():
            return None
        snapshot = raw.get("snapshot")
        if not isinstance(snapshot, dict):
            return None
        reference = snapshot.get("reference")
        samples = snapshot.get("samples")
        if (
            not isinstance(reference, list)
            or not isinstance(samples, int)
            or samples < 1
            or any(
                not isinstance(value, (int, float)) or not math.isfinite(value)
                for value in reference
            )
        ):
            return None
        return AdaptiveEmptyReferenceSnapshot(tuple(float(value) for value in reference), samples)

    def save(self, key: AdaptiveReferenceKey, snapshot: AdaptiveEmptyReferenceSnapshot) -> None:
        if not snapshot.reference or snapshot.samples < 1:
            return
        if any(not math.isfinite(value) for value in snapshot.reference):
            return
        record = {
            "key": key.as_mapping(),
            "snapshot": {"reference": list(snapshot.reference), "samples": snapshot.samples},
        }
        with self._lock:
            if self._references.get(key.identifier()) == record:
                return
            self._references[key.identifier()] = record
            self._write_locked()

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return {}
        if not isinstance(payload, dict) or payload.get("schema_version") != self._SCHEMA_VERSION:
            return {}
        references = payload.get("references")
        return references if isinstance(references, dict) else {}

    def _write_locked(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        payload = {"schema_version": self._SCHEMA_VERSION, "references": self._references}
        with open(temporary, "w", encoding="utf-8") as handle:
            os.chmod(temporary, 0o600)
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)
