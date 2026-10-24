"""Durable, geometry-bound storage for trusted adaptive empty references."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Any

from tunglam_apriltag.detection.partial_tag_matcher import AdaptiveEmptyReferenceSnapshot

LOGGER = logging.getLogger(__name__)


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

    _SCHEMA_VERSION = 3

    def __init__(self, path: Path | str, *, background_writes: bool = False) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._references = self._read()
        self._condition = threading.Condition(self._lock)
        self._background_writes = background_writes
        self._generation = 0
        self._persisted_generation = 0
        self._write_error: Exception | None = None
        self._closed = False
        self._writer: threading.Thread | None = None
        if background_writes:
            self._writer = threading.Thread(
                target=self._background_write_loop,
                name="warehouse-adaptive-reference-writer",
                daemon=True,
            )
            self._writer.start()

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
        updated_at = snapshot.get("updated_at")
        initial_thumbnails = snapshot.get(
            "initial_thumbnails", snapshot.get("thumbnails", [])
        )
        recent_thumbnails = snapshot.get("recent_thumbnails", [])
        if (
            not isinstance(reference, list)
            or not isinstance(samples, int)
            or samples < 1
            or any(
                not isinstance(value, (int, float)) or not math.isfinite(value)
                for value in reference
            )
            or (
                updated_at is not None
                and (not isinstance(updated_at, (int, float)) or not math.isfinite(updated_at))
            )
            or not isinstance(initial_thumbnails, list)
            or not isinstance(recent_thumbnails, list)
        ):
            return None
        try:
            decoded_initial_thumbnails = tuple(
                base64.b64decode(value.encode("ascii"), validate=True)
                for value in initial_thumbnails
                if isinstance(value, str)
            )
            decoded_recent_thumbnails = tuple(
                base64.b64decode(value.encode("ascii"), validate=True)
                for value in recent_thumbnails
                if isinstance(value, str)
            )
        except (ValueError, UnicodeEncodeError):
            return None
        if (
            len(decoded_initial_thumbnails) != len(initial_thumbnails)
            or len(decoded_recent_thumbnails) != len(recent_thumbnails)
        ):
            return None
        return AdaptiveEmptyReferenceSnapshot(
            tuple(float(value) for value in reference),
            samples,
            float(updated_at) if updated_at is not None else None,
            decoded_initial_thumbnails,
            decoded_recent_thumbnails,
        )

    def save(self, key: AdaptiveReferenceKey, snapshot: AdaptiveEmptyReferenceSnapshot) -> None:
        if not snapshot.reference or snapshot.samples < 1:
            return
        if any(not math.isfinite(value) for value in snapshot.reference):
            return
        record = {
            "key": key.as_mapping(),
            "snapshot": {
                "reference": list(snapshot.reference),
                "samples": snapshot.samples,
                "updated_at": snapshot.updated_at,
                "initial_thumbnails": [
                    base64.b64encode(image).decode("ascii")
                    for image in snapshot.initial_thumbnails[:5]
                ],
                "recent_thumbnails": [
                    base64.b64encode(image).decode("ascii")
                    for image in snapshot.recent_thumbnails[-5:]
                ],
            },
        }
        with self._condition:
            if self._closed:
                raise RuntimeError("adaptive reference store is closed")
            # Cache IO failures must not turn healthy camera frames into faults.
            if self._references.get(key.identifier()) == record:
                return
            self._references[key.identifier()] = record
            self._generation += 1
            if self._background_writes:
                self._condition.notify_all()
            else:
                self._write_locked()

    def _background_write_loop(self) -> None:
        """Coalesce pending updates; never hold the camera's store lock during fsync."""
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: self._generation > self._persisted_generation or self._closed
                )
                if self._generation <= self._persisted_generation:
                    return
                generation = self._generation
                references = dict(self._references)
            try:
                self._write_snapshot(references)
            except Exception as exc:
                LOGGER.error("Adaptive reference cache write failed: %s", exc)
                with self._condition:
                    self._write_error = exc
                    self._condition.notify_all()
                return
            with self._condition:
                self._persisted_generation = generation
                self._condition.notify_all()

    def flush(self, *, timeout_s: float = 30.0) -> None:
        """Wait for snapshots accepted before this call, or report disk failure."""
        if self._writer is None:
            return
        deadline = time.monotonic() + timeout_s
        with self._condition:
            target = self._generation
            while self._persisted_generation < target and self._write_error is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("adaptive reference flush exceeded deadline")
                self._condition.wait(timeout=remaining)
            if self._write_error is not None:
                raise RuntimeError("adaptive reference persistence failed") from self._write_error

    def close(self) -> None:
        """Reject new samples and persist all accepted ones on orderly shutdown."""
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        try:
            self.flush()
        finally:
            if self._writer is not None:
                self._writer.join(timeout=5.0)
                if self._writer.is_alive():
                    raise TimeoutError("adaptive reference writer did not stop")

    def _read(self) -> dict[str, dict[str, Any]]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return {}
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") not in {1, 2, self._SCHEMA_VERSION}
        ):
            return {}
        references = payload.get("references")
        return references if isinstance(references, dict) else {}

    def inspection_rows(self) -> list[dict[str, Any]]:
        """Return only safe metadata needed by the administrator evidence panel."""
        with self._lock:
            records = list(self._references.items())
        rows = []
        for reference_id, record in records:
            if not isinstance(reference_id, str) or not isinstance(record, dict):
                continue
            key = record.get("key")
            snapshot = record.get("snapshot")
            if not isinstance(key, dict) or not isinstance(snapshot, dict):
                continue
            samples = snapshot.get("samples")
            initial_thumbnails = snapshot.get(
                "initial_thumbnails", snapshot.get("thumbnails", [])
            )
            recent_thumbnails = snapshot.get("recent_thumbnails", [])
            if (
                not isinstance(samples, int)
                or not isinstance(initial_thumbnails, list)
                or not isinstance(recent_thumbnails, list)
            ):
                continue
            rows.append(
                {
                    "reference_id": reference_id,
                    "camera_id": key.get("camera_id"),
                    "slot_id": key.get("slot_id"),
                    "tag_id": key.get("tag_id"),
                    "samples": samples,
                    "updated_at": snapshot.get("updated_at"),
                    "initial_thumbnail_count": len(initial_thumbnails),
                    "recent_thumbnail_count": len(recent_thumbnails),
                    "thumbnail_count": len(initial_thumbnails) + len(recent_thumbnails),
                    "similarity_threshold": 0.96,
                }
            )
        return sorted(rows, key=lambda row: (str(row["slot_id"]), str(row["camera_id"])))

    def thumbnail(self, reference_id: str, index: int) -> bytes | None:
        """Return exactly one stored ROI thumbnail, never a full camera frame."""
        with self._lock:
            record = self._references.get(reference_id)
        if not isinstance(record, dict) or index < 0:
            return None
        snapshot = record.get("snapshot")
        initial_thumbnails = (
            snapshot.get("initial_thumbnails", snapshot.get("thumbnails", []))
            if isinstance(snapshot, dict)
            else []
        )
        recent_thumbnails = (
            snapshot.get("recent_thumbnails", []) if isinstance(snapshot, dict) else []
        )
        if not isinstance(initial_thumbnails, list) or not isinstance(recent_thumbnails, list):
            return None
        thumbnails = initial_thumbnails + recent_thumbnails
        if index >= len(thumbnails):
            return None
        encoded = thumbnails[index]
        if not isinstance(encoded, str):
            return None
        try:
            return base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError):
            return None

    def _write_locked(self) -> None:
        """Legacy synchronous path; caller holds the store lock."""
        self._write_snapshot(self._references)

    def _write_snapshot(self, references: dict[str, dict[str, Any]]) -> None:
        """Atomically write an immutable generation outside the producer lock."""
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        payload = {"schema_version": self._SCHEMA_VERSION, "references": references}
        with open(temporary, "w", encoding="utf-8") as handle:
            os.chmod(temporary, 0o600)
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)

