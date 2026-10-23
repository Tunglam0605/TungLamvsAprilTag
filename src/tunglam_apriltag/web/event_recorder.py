"""Asynchronous, observation-only structured event recorder.

This module deliberately has no imports from the recognition, FSM, or output
packages.  Producers only enqueue a small immutable JSON record; disk I/O and
retention run in the dedicated writer thread.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

LOGGER = logging.getLogger(__name__)
SCHEMA_VERSION = 1
SENSITIVE_KEY = re.compile(
    r"(?:pass(?:word)?|secret|token|session|cookie|credential|authorization|"
    r"api[_ -]?key|rtsp|url)",
    re.I,
)
URI_CREDENTIALS = re.compile(r"(?P<scheme>[a-z][a-z0-9+.-]*://)[^\s/@]+@", re.I)
SENSITIVE_ASSIGNMENT = re.compile(
    r"(?P<key>\b(?:access[_-]?token|refresh[_-]?token|authorization|x-authorization|"
    r"password|passwd|token|secret|credential|api[_ -]?key))"
    r"(?P<separator>\s*(?:=|:)\s*)(?P<value>[^\s&#,;]+)",
    re.I,
)
AUTHORIZATION_HEADER = re.compile(
    r"(?P<header>\b(?:authorization|x-authorization)\s*:\s*)"
    r"(?:bearer|basic)\s+[^\s,;]+",
    re.I,
)
AUTH_SCHEME = re.compile(r"\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]+", re.I)
SENSITIVE_QUERY = re.compile(
    r"(?P<key>[?&](?:access[_-]?token|refresh[_-]?token|authorization|x-authorization|"
    r"password|passwd|token|secret|credential|api[_ -]?key)=)[^&#\s]*",
    re.I,
)
EVENT_TYPES = frozenset(
    {
        "SLOT_STATE_TRANSITION",
        "CAMERA_STATE_CHANGE",
        "CAMERA_FAULT",
        "GEOMETRY_EVENT",
        "QUALIFICATION_CAPTURE",
    }
)


@dataclass(frozen=True)
class EventRecorderConfig:
    """Bounded recorder settings; disabled by default."""

    enabled: bool = False
    queue_size: int = 256
    max_records: int = 10_000
    max_bytes: int = 64 * 1024 * 1024
    max_age_seconds: float = 7 * 24 * 60 * 60
    shutdown_timeout_s: float = 2.0

    def __post_init__(self) -> None:
        if self.queue_size < 1:
            raise ValueError("queue_size must be at least 1")
        if self.max_records < 1:
            raise ValueError("max_records must be at least 1")
        if self.max_bytes < 1:
            raise ValueError("max_bytes must be at least 1")
        if self.max_age_seconds <= 0:
            raise ValueError("max_age_seconds must be positive")
        if self.shutdown_timeout_s < 0:
            raise ValueError("shutdown_timeout_s must not be negative")


def sanitize_metadata(value: Any) -> Any:
    """Remove secret-looking keys recursively before diagnostic persistence."""
    if isinstance(value, dict):
        return {
            str(key): "[REDACTED]" if SENSITIVE_KEY.search(str(key)) else sanitize_metadata(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_metadata(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _redact_string(str(value))


def _redact_string(value: str) -> str:
    """Mask credentials embedded in free-form diagnostic text."""
    value = URI_CREDENTIALS.sub(
        lambda match: f"{match.group('scheme')}[REDACTED]@",
        value,
    )
    value = SENSITIVE_QUERY.sub(lambda match: f"{match.group('key')}[REDACTED]", value)
    value = AUTH_SCHEME.sub("[REDACTED]", value)
    value = SENSITIVE_ASSIGNMENT.sub(
        lambda match: f"{match.group('key')}{match.group('separator')}[REDACTED]",
        value,
    )
    value = AUTHORIZATION_HEADER.sub(lambda match: f"{match.group('header')}[REDACTED]", value)
    return value


class EventRecorder:
    """Append JSONL records asynchronously; failures are contained to diagnostics."""

    def __init__(
        self,
        path: Path | str,
        *,
        config: EventRecorderConfig | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path).resolve()
        self.config = config or EventRecorderConfig()
        self._clock = clock
        self._queue: queue.Queue[dict[str, Any] | object] = queue.Queue(
            maxsize=max(1, self.config.queue_size)
        )
        self._stop = threading.Event()
        self._accepting = bool(self.config.enabled)
        self._closed = False
        self._lock = threading.Lock()
        self._counters = {
            "accepted": 0,
            "dropped_queue_full": 0,
            "writer_failures": 0,
            "retention_failures": 0,
        }
        self._thread: threading.Thread | None = None
        if self.config.enabled:
            self._thread = threading.Thread(
                target=self._writer, name="apriltag-event-recorder", daemon=True
            )
            self._thread.start()

    def record(self, event_type: str, **fields: Any) -> bool:
        """Enqueue an observation without blocking the calling path."""
        if not self._accepting:
            return False
        event = {
            "schema_version": SCHEMA_VERSION,
            "event_id": uuid.uuid4().hex,
            "timestamp": float(fields.pop("timestamp", self._clock())),
            "event_type": event_type if event_type in EVENT_TYPES else "GEOMETRY_EVENT",
            "camera_id": sanitize_metadata(fields.pop("camera_id", None)),
            "slot_id": sanitize_metadata(fields.pop("slot_id", None)),
            "previous_state": sanitize_metadata(fields.pop("previous_state", None)),
            "current_state": sanitize_metadata(fields.pop("current_state", None)),
            "reason": sanitize_metadata(fields.pop("reason", None)),
            "expected_tag_id": sanitize_metadata(fields.pop("expected_tag_id", None)),
            "detected_tag_id": sanitize_metadata(fields.pop("detected_tag_id", None)),
            "decision_margin": sanitize_metadata(fields.pop("decision_margin", None)),
            "hamming": sanitize_metadata(fields.pop("hamming", None)),
            "partial_match_evidence": sanitize_metadata(fields.pop("partial_match_evidence", None)),
            "geometry_status": sanitize_metadata(fields.pop("geometry_status", None)),
            "image_quality_status": sanitize_metadata(fields.pop("image_quality_status", None)),
            "camera_health": sanitize_metadata(fields.pop("camera_health", None)),
            "metadata": sanitize_metadata(fields.pop("metadata", fields)),
        }
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            with self._lock:
                self._counters["dropped_queue_full"] += 1
            return False
        with self._lock:
            self._counters["accepted"] += 1
        return True

    def summary(self) -> dict[str, Any]:
        """Read-only counts and the latest persisted event, without exposing paths."""
        events = self.query(limit=self.config.max_records)
        with self._lock:
            counters = dict(self._counters)
        counts: dict[str, int] = {}
        for event in events:
            counts[event["event_type"]] = counts.get(event["event_type"], 0) + 1
        return {
            "enabled": self.config.enabled,
            "counts": counts,
            "latest": events[0] if events else None,
            **counters,
        }

    def query(self, *, limit: int = 100, event_type: str | None = None) -> list[dict[str, Any]]:
        """Return newest-first JSONL events; corrupt lines are ignored safely."""
        if not self.path.is_file():
            return []
        try:
            rows = []
            with self.path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if event_type is None or event.get("event_type") == event_type:
                        rows.append(event)
            return list(reversed(rows[-max(1, int(limit)) :]))
        except OSError:
            return []

    def close(self) -> None:
        """Stop accepting work and drain accepted records within a bounded join."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._accepting = False
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=max(0.0, self.config.shutdown_timeout_s))

    def _writer(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=0.1)
            except queue.Empty:
                if self._stop.is_set():
                    return
                continue
            try:
                self._append(item)
            except Exception:
                with self._lock:
                    self._counters["writer_failures"] += 1
                LOGGER.exception("Event recorder writer failure")
            finally:
                self._queue.task_done()

    def _append(self, event: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = (json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
        descriptor = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(descriptor, payload)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        self._cleanup()

    def _cleanup(self) -> None:
        """Deterministically retain newest valid rows by age, count, and bytes."""
        now = self._clock()
        retained: list[bytes] = []
        replacement: Path | None = None
        try:
            lines = self.path.read_bytes().splitlines()
            for line in lines:
                try:
                    event = json.loads(line)
                    if now - float(event.get("timestamp", 0)) <= self.config.max_age_seconds:
                        retained.append(line)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
            retained = retained[-max(1, self.config.max_records) :]
            total = sum(len(line) + 1 for line in retained)
            while retained and total > max(1, self.config.max_bytes):
                total -= len(retained.pop(0)) + 1
            replacement = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
            with replacement.open("xb") as stream:
                for line in retained:
                    stream.write(line + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(replacement, self.path)
        except OSError:
            self._record_retention_failure()
            LOGGER.debug("Event recorder retention cleanup deferred", exc_info=True)
            if replacement is not None:
                try:
                    replacement.unlink(missing_ok=True)
                except OSError:
                    self._record_retention_failure()
                    LOGGER.debug(
                        "Event recorder retention temporary cleanup deferred",
                        exc_info=True,
                    )

    def _record_retention_failure(self) -> None:
        with self._lock:
            self._counters["retention_failures"] += 1

