"""Regression tests for the 24-hour event timeline contract."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from http import HTTPStatus
from http.client import HTTPConnection
from pathlib import Path

import pytest

from tunglam_apriltag.warehouse.event_store import WarehouseEventStore
from tunglam_apriltag.web import application as application_module
from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.http import WebUiThreadingHTTPServer, make_handler


def test_status_exposes_when_current_runtime_state_became_available(
    tmp_path: Path,
) -> None:
    before = time.time()
    application = WebUiApplication(
        tmp_path / "monitoring.toml",
        "test-token-is-long-enough",
        database_path=tmp_path / "warehouse.db",
    )
    application.save_history_config({"enabled": True})
    try:
        assert application.service_started_at is None
        application.start()
        after = time.time()
        status = application.status()

        assert before <= status["service_started_at"] <= after
        assert status["service_started_at"] == application.service_started_at
    finally:
        application.close()


def test_local_history_is_off_by_default_and_can_toggle_without_stopping_output(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    application = WebUiApplication(
        config_path,
        "test-token-is-long-enough",
        database_path=tmp_path / "warehouse.db",
    )
    try:
        application.start()
        assert application.history_config() == {"enabled": False}
        assert application.status()["local_history_enabled"] is False
        assert application._runtime_id is None  # noqa: SLF001 - lifecycle contract
        # Temporary history remains visible during this server process, but
        # SQLite is not created or written while durable storage is off.
        application._temporary_event_store.record_camera_health("gate-a", None, "online")  # noqa: SLF001
        assert [event["camera_id"] for event in application.events("camera", 10, since=0.0)] == [
            "gate-a"
        ]
        assert application.event_coverage(0.0)[-1]["ended_at"] is None
        assert not (tmp_path / "warehouse.db").exists()

        application.save_history_config({"enabled": True})
        assert application.history_config() == {"enabled": True}
        assert application._runtime_id is not None  # noqa: SLF001

        application.event_store.record_camera_health("gate-b", None, "online")
        assert application.event_store.flush()
        assert [event["camera_id"] for event in application.events("camera", 10, since=0.0)] == [
            "gate-b"
        ]
        assert (tmp_path / "warehouse.db").exists()

        application.save_history_config({"enabled": False})
        assert application._runtime_id is None  # noqa: SLF001
        application._temporary_event_store.record_camera_health("gate-c", None, "online")  # noqa: SLF001
        assert application.event_store.flush()
        assert [event["camera_id"] for event in application.events("camera", 10, since=0.0)] == [
            "gate-c",
            "gate-a",
        ]
        assert "local_history_enabled = false" in config_path.read_text(encoding="utf-8")
    finally:
        application.close()


def test_event_api_returns_runtime_boundary_without_rewriting_event_times() -> None:
    class TimelineApplication:
        service_started_at = 32_400.0  # 09:00:00

        @staticmethod
        def authorized(_cookie: str | None) -> bool:
            return True

        @staticmethod
        def events(
            event_type: str | None,
            limit: int,
            since: float | None,
        ) -> list[dict[str, object]]:
            assert event_type == "slot"
            assert limit == 1000
            assert since == 0.0
            return [
                {
                    "id": 1,
                    "type": "slot",
                    "occurred_at": 32_405.0,
                    "slot_id": "R01C01",
                    "old_state": "UNKNOWN",
                    "new_state": "EMPTY",
                }
            ]

        @staticmethod
        def event_coverage(since: float | None) -> list[dict[str, float | None]]:
            assert since == 0.0
            return [
                {"started_at": 32_400.0, "ended_at": 36_000.0},
                {"started_at": 39_600.0, "ended_at": None},
            ]

    server = WebUiThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(TimelineApplication()),  # type: ignore[arg-type]
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        connection.request("GET", "/api/v1/events?type=slot&limit=1000&since=0")
        response = connection.getresponse()
        body = json.loads(response.read())

        assert response.status == HTTPStatus.OK
        assert body["service_started_at"] == 32_400.0
        assert body["runtime_coverage"] == [
            {"started_at": 32_400.0, "ended_at": 36_000.0},
            {"started_at": 39_600.0, "ended_at": None},
        ]
        assert body["events"][0]["occurred_at"] == 32_405.0
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_runtime_boundary_is_epoch_seconds_not_monotonic_time(
    tmp_path: Path,
) -> None:
    application = WebUiApplication(
        tmp_path / "monitoring.toml",
        "test-token-is-long-enough",
        database_path=tmp_path / "warehouse.db",
    )
    application.save_history_config({"enabled": True})
    try:
        application.start()
        # A modern Unix timestamp is orders of magnitude larger than machine
        # uptime, and can be compared directly with event.occurred_at.
        assert application.service_started_at > 1_500_000_000
        assert application.metrics()["uptime_s"] < 60
    finally:
        application.close()


def test_runtime_boundary_is_recorded_after_configuration_load(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    original_load = application_module.load_monitoring_config
    config_loaded_at: list[float] = []

    def observed_load(path: Path):
        config = original_load(path)
        config_loaded_at.append(time.time())
        return config

    monkeypatch.setattr(application_module, "load_monitoring_config", observed_load)
    application = WebUiApplication(
        tmp_path / "monitoring.toml",
        "test-token-is-long-enough",
        database_path=tmp_path / "warehouse.db",
    )
    application.save_history_config({"enabled": True})
    try:
        assert config_loaded_at
        assert application.service_started_at is None
        application.start()
        assert application.service_started_at >= config_loaded_at[0]
    finally:
        application.close()


def test_restart_keeps_prior_events_but_marks_the_new_runtime_boundary(
    tmp_path: Path,
) -> None:
    """Persistent audit history and current runtime coverage are different concepts."""
    config_path = tmp_path / "monitoring.toml"
    database_path = tmp_path / "warehouse.db"
    first = WebUiApplication(
        config_path,
        "test-token-is-long-enough",
        database_path=database_path,
    )
    first.save_history_config({"enabled": True})
    first.start()
    first.event_store.record_camera_health("gate-a", None, "online", "connected")
    assert first.event_store.flush()
    first_events = first.events("camera", 10, since=0.0)
    # Record a proven-alive point after the start timestamp on coarse clocks.
    first.event_coverage(0.0)
    first.close()
    # Preserve a measurable downtime boundary on coarse/virtualized clocks.
    time.sleep(0.01)

    second = WebUiApplication(
        config_path,
        "test-token-is-long-enough",
        database_path=database_path,
    )
    try:
        second.start()
        events_after_restart = second.events("camera", 10, since=0.0)

        assert events_after_restart == first_events
        assert events_after_restart[0]["occurred_at"] < second.service_started_at
        coverage = second.event_coverage(0.0)
        assert len(coverage) == 2
        assert coverage[0]["ended_at"] is not None
        assert coverage[0]["ended_at"] < coverage[1]["started_at"]
        assert coverage[1]["ended_at"] is None
    finally:
        second.close()


def test_crashed_runtime_ends_at_last_heartbeat_when_next_run_starts(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "warehouse.db"
    crashed = WarehouseEventStore(database_path)
    crashed.start_runtime(runtime_id="run-1", started_at=100.0)
    crashed.heartbeat_runtime("run-1", seen_at=110.0)
    crashed.close()  # Simulate process loss: no stop_runtime call.

    restarted = WarehouseEventStore(database_path)
    restarted.start_runtime(runtime_id="run-2", started_at=200.0)
    coverage = restarted.runtime_coverage(
        0.0,
        300.0,
        active_runtime_id="run-2",
    )
    restarted.stop_runtime("run-2", stopped_at=250.0)
    restarted.close()

    assert coverage == [
        {
            "runtime_id": "run-1",
            "from": 100.0,
            "to": 110.0,
            "active": False,
            "stop_reason": "stale",
        },
        {
            "runtime_id": "run-2",
            "from": 200.0,
            "to": 300.0,
            "active": True,
            "stop_reason": None,
        },
    ]


def test_orphan_runtime_coverage_is_bounded_without_a_new_start(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "warehouse.db"
    crashed = WarehouseEventStore(database_path)
    crashed.start_runtime(runtime_id="run-1", started_at=100.0)
    crashed.heartbeat_runtime("run-1", seen_at=110.0)
    crashed.close()

    reader = WarehouseEventStore(database_path)
    try:
        coverage = reader.runtime_coverage(
            0.0,
            1_000.0,
            heartbeat_timeout_s=15.0,
        )
    finally:
        reader.close()

    assert coverage[0]["from"] == 100.0
    assert coverage[0]["to"] == 125.0
    assert coverage[0]["active"] is False


def test_constructing_a_second_application_does_not_close_the_running_session(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    database_path = tmp_path / "warehouse.db"
    running = WebUiApplication(
        config_path,
        "test-token-is-long-enough",
        database_path=database_path,
    )
    running.save_history_config({"enabled": True})
    running.start()
    duplicate = WebUiApplication(
        config_path,
        "test-token-is-long-enough",
        database_path=database_path,
    )
    try:
        assert duplicate.service_started_at is None
        assert running.event_coverage(0.0)[-1]["ended_at"] is None
    finally:
        duplicate.close()
        running.close()


def test_runtime_schema_migrates_an_existing_event_database(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "warehouse.db"
    connection = sqlite3.connect(database_path)
    connection.executescript(
        """
        CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY);
        INSERT INTO schema_migrations(version) VALUES (2);
        CREATE TABLE slot_state_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at REAL NOT NULL,
            slot_id TEXT NOT NULL, old_state TEXT, new_state TEXT NOT NULL,
            confidence REAL NOT NULL, reason TEXT NOT NULL
        );
        """
    )
    connection.commit()
    connection.close()

    store = WarehouseEventStore(database_path)
    try:
        store.start_runtime(runtime_id="migrated-run", started_at=50.0)
        coverage = store.runtime_coverage(
            0.0,
            100.0,
            active_runtime_id="migrated-run",
        )
    finally:
        store.stop_runtime("migrated-run", stopped_at=75.0)
        store.close()

    assert coverage[0]["runtime_id"] == "migrated-run"
    assert coverage[0]["from"] == 50.0
