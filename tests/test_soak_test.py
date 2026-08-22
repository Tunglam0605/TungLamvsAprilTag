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


def test_metrics_parsing_and_checkpoint_schema(soak_module) -> None:
    metrics = {
        "active_camera_count": 2,
        "cameras": [
            {
                "state": "running",
                "capture_thread_alive": True,
                "processing_thread_alive": True,
                "reconnect_count": 3,
            },
            {
                "state": "fault",
                "capture_thread_alive": False,
                "processing_thread_alive": True,
                "reconnect_count": 2,
            },
        ],
        "event_recorder": {"enabled": True, "dropped_queue_full": 4, "writer_failures": 1},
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
        },
        "event_recorder": {"drops": 4, "failures": 1},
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
