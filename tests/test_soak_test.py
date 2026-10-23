"""Deterministic coverage for the operator-side soak checkpoint collector."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def soak_module():
    source = Path(__file__).parents[1] / "scripts" / "soak_test.py"
    spec = importlib.util.spec_from_file_location("soak_test", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tokens_are_environment_only_and_never_echoed(soak_module, capsys) -> None:
    secret = "do-not-print-this-secret"
    assert soak_module.load_tokens(
        {"APRILTAG_WEBUI_TOKEN": "operator", "APRILTAG_CAMERA_ADMIN_TOKEN": "admin"}
    ) == ("operator", "admin")
    with pytest.raises(ValueError):
        soak_module.load_tokens({"APRILTAG_WEBUI_TOKEN": "operator"})
    assert soak_module.main(["--token", secret]) == 2
    output = capsys.readouterr()
    assert secret not in output.out + output.err
    assert "environment variables" in output.err


@pytest.mark.parametrize(
    "url",
    [
        "http://user:password@127.0.0.1:8080",
        "http://user@localhost:8080",
        "http://127.0.0.1:8080/?token=secret",
        "https://localhost:8080/#access_token=secret",
        "http://[::1]:8080/api/auth/login",
        "http://example.test:8080",
    ],
)
def test_local_base_url_rejects_credentials_and_non_origin_urls(soak_module, url) -> None:
    with pytest.raises(ValueError):
        soak_module._local_base_url(url)


def test_local_base_url_accepts_local_origins_only(soak_module) -> None:
    assert soak_module._local_base_url("http://localhost:8080/") == "http://localhost:8080"
    assert soak_module._local_base_url("https://[::1]") == "https://[::1]"


def test_metrics_parsing_and_checkpoint_schema(soak_module) -> None:
    metrics = {
        "active_camera_count": 2,
        "required_camera_ids": ["cam-1"],
        "cameras": [
            {
                "id": "cam-1",
                "enabled": True,
                "state": "online",
                "capture_thread_alive": True,
                "processing_thread_alive": True,
                "reconnect_count": 3,
            },
            {
                "id": "cam-2",
                "enabled": True,
                "state": "fault",
                "capture_thread_alive": False,
                "processing_thread_alive": True,
                "reconnect_count": 2,
            },
        ],
        "event_recorder": {
            "enabled": True,
            "dropped_queue_full": 4,
            "writer_failures": 1,
            "retention_failures": 0,
        },
        "safety_invariants": {"stable_transitions_total": 8, "unsafe_empty_transitions": 0},
    }
    checkpoint = soak_module.build_checkpoint(
        metrics,
        timestamp=100.0,
        elapsed_s=20.0,
        systemd={"main_pid": 123, "service_restarts": 9},
        initial_service_restarts=7,
        process_restarts=1,
        memory=(1024, 2048),
        journal=(False, True),
    )
    assert checkpoint == {
        "timestamp": 100.0,
        "elapsed_s": 20.0,
        "evidence_valid": True,
        "monitor_errors": [],
        "process_restarts": 1,
        "service_restarts": 2,
        "crash": False,
        "oom": True,
        "memory_rss_bytes": 1024,
        "memory_peak_rss_bytes": 2048,
        "camera_health": {
            "active": 2,
            "healthy": 1,
            "reconnects": 5,
            "isolation_preserved": True,
            "cameras": {
                "cam-1": {
                    "enabled": True,
                    "state": "online",
                    "reconnect_count": 3,
                    "capture_thread_alive": True,
                    "processing_thread_alive": True,
                },
                "cam-2": {
                    "enabled": True,
                    "state": "fault",
                    "reconnect_count": 2,
                    "capture_thread_alive": False,
                    "processing_thread_alive": True,
                },
            },
            "active_ids": ["cam-1", "cam-2"],
        },
        "event_recorder": {"drops": 4, "failures": 1, "retention_failures": 0},
        "required_camera_ids": ["cam-1"],
        "safety_counters": {"unsafe_empty_transitions": 0},
    }


def test_systemd_proc_and_journal_parsing(soak_module) -> None:
    def command(argv):
        if argv[0] == "systemctl":
            return "1234\n6\n"
        if argv[0] == "cat":
            return "VmRSS:\t 12 kB\nVmHWM:\t34 kB\n"
        return "Main process exited; Out of memory: Killed process 1234"

    assert soak_module._systemd_properties("unit", command) == {
        "main_pid": 1234,
        "service_restarts": 6,
    }
    assert soak_module._proc_memory(1234, command) == (12 * 1024, 34 * 1024)
    assert soak_module._journal_flags("unit", 100.0, command) == (True, True)


def test_invalid_metrics_are_not_silently_defaulted(soak_module) -> None:
    with pytest.raises(ValueError):
        soak_module.parse_metrics({"active_camera_count": 1, "cameras": []})


def test_monitor_read_failures_are_redacted_and_fail_closed(soak_module) -> None:
    with pytest.raises(soak_module.MonitorError, match="systemd_read_failed"):
        soak_module._systemd_properties("unit", lambda _argv: None)
    with pytest.raises(soak_module.MonitorError, match="proc_memory_read_failed"):
        soak_module._proc_memory(42, lambda _argv: None)
    with pytest.raises(soak_module.MonitorError, match="journal_read_failed"):
        soak_module._journal_flags("unit", 0, lambda _argv: None)
    checkpoint = soak_module._invalid_checkpoint(1.0, 1.0, ["metrics_read_or_parse_failed"])
    assert checkpoint == {
        "timestamp": 1.0,
        "elapsed_s": 1.0,
        "evidence_valid": False,
        "monitor_errors": ["metrics_read_or_parse_failed"],
    }


def test_systemd_restart_counter_regression_is_invalid(soak_module) -> None:
    metrics = {
        "active_camera_count": 1,
        "required_camera_ids": ["cam-1"],
        "cameras": [{
            "id": "cam-1", "enabled": True, "state": "online",
            "capture_thread_alive": True, "processing_thread_alive": True,
            "reconnect_count": 0,
        }],
        "event_recorder": {
            "dropped_queue_full": 0, "writer_failures": 0, "retention_failures": 0,
        },
        "safety_invariants": {"unsafe_empty_transitions": 0},
    }
    with pytest.raises(soak_module.MonitorError, match="systemd_restart_counter_regression"):
        soak_module.build_checkpoint(
            metrics,
            timestamp=10.0,
            elapsed_s=10.0,
            systemd={"main_pid": 123, "service_restarts": 0},
            initial_service_restarts=5,
            process_restarts=0,
            memory=(1, 1),
            journal=(False, False),
        )
