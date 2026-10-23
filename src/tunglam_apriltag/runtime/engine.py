"""Idempotent, independently switchable runtime with observable transitions.

HTTP is deliberately outside this module. Both application compositions own
their own EngineController and supply only their own start/stop functions.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

_TRANSIENT = frozenset(("STARTING", "STOPPING"))


class EngineController:
    """Serialize engine transitions without holding the status lock over I/O."""

    def __init__(
        self,
        start: Callable[[], None],
        stop: Callable[[], None],
        initially_enabled: bool = False,
    ) -> None:
        self._start_callback = start
        self._stop_callback = stop
        self._condition = threading.Condition(threading.RLock())
        self._state = "STOPPED"
        self._desired_enabled = bool(initially_enabled)
        self._error_code: str | None = None
        self._transition_at = time.time()

    def _status_locked(self) -> dict[str, Any]:
        return {
            "state": self._state,
            "desired_enabled": self._desired_enabled,
            "error_code": self._error_code,
            "transition_at": self._transition_at,
        }

    def status(self) -> dict[str, Any]:
        """Return public state without exposing RTSP URLs or exception text."""
        with self._condition:
            return self._status_locked()

    def _finish(self, state: str, error_code: str | None = None) -> dict[str, Any]:
        with self._condition:
            self._state = state
            self._error_code = error_code
            self._transition_at = time.time()
            self._condition.notify_all()
            return self._status_locked()

    def start(self) -> dict[str, Any]:
        """Start at most once, ensuring FAILED state is cleaned before retry."""
        with self._condition:
            while self._state in _TRANSIENT:
                self._condition.wait()
            if self._state == "RUNNING":
                return self._status_locked()
            recovering = self._state == "FAILED"
            self._desired_enabled = True
            self._state = "STARTING"
            self._error_code = None
            self._transition_at = time.time()

        if recovering:
            try:
                self._stop_callback()
            except Exception:
                return self._finish("FAILED", "cleanup_failed")
        try:
            self._start_callback()
        except Exception:
            try:
                self._stop_callback()
            except Exception:
                return self._finish("FAILED", "cleanup_failed")
            return self._finish("FAILED", "start_failed")
        return self._finish("RUNNING")

    def stop(self) -> dict[str, Any]:
        """Stop resources; a failed teardown remains retryable and visible."""
        with self._condition:
            while self._state in _TRANSIENT:
                self._condition.wait()
            self._desired_enabled = False
            if self._state == "STOPPED":
                return self._status_locked()
            self._state = "STOPPING"
            self._error_code = None
            self._transition_at = time.time()
        try:
            self._stop_callback()
        except Exception:
            return self._finish("FAILED", "stop_failed")
        return self._finish("STOPPED")
