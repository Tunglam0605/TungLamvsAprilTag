"""Both WebUIs boot as separate OS processes without opening RTSP by default."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from tunglam_apriltag.camera.config_persistence import MonitoringConfig, save_monitoring_config
from tunglam_apriltag.runtime.split_config import split_config_files


def _unused_port() -> int:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return int(server.getsockname()[1])


def _wait_for_http(port: int, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"WebUI exited early with code {process.returncode}")
        try:
            with urlopen(f"http://127.0.0.1:{port}/", timeout=0.5) as response:
                assert response.status == 200
                return
        except (OSError, URLError):
            time.sleep(0.08)
    raise AssertionError("WebUI did not bind within the startup deadline")


def test_live_and_warehouse_http_processes_start_independently(tmp_path: Path) -> None:
    source = tmp_path / "combined.toml"
    save_monitoring_config(source, MonitoringConfig())
    live_path, warehouse_path = split_config_files(source, tmp_path / "config")
    env = dict(os.environ)
    env["APRILTAG_WEBUI_TOKEN"] = "test-live-operator-token"
    env["APRILTAG_CAMERA_ADMIN_TOKEN"] = "test-live-admin-token"
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    processes = []
    try:
        for module, config in (
            ("tunglam_apriltag.runtime.live_main", live_path),
            ("tunglam_apriltag.runtime.warehouse_main", warehouse_path),
        ):
            port = _unused_port()
            process = subprocess.Popen(
                [
                    sys.executable, "-m", module, "--config", str(config),
                    "--bind", "127.0.0.1", "--port", str(port),
                ],
                cwd=str(tmp_path),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            processes.append(process)
            _wait_for_http(port, process)
        assert all(process.poll() is None for process in processes)
    finally:
        for process in processes:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
