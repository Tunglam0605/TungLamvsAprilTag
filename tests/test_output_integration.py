"""Tests for the read-only FMS output contract and destination settings."""

from __future__ import annotations

import json
import pathlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tunglam_apriltag.camera.manager import (
    load_monitoring_config,
    monitoring_config_from_mapping,
    monitoring_config_to_mapping,
    save_monitoring_config,
)
from tunglam_apriltag.output import OutputIntegrationConfig, OutputPublisher
from tunglam_apriltag.webui import WebUiApplication, make_handler


def test_output_integration_round_trips_and_redacts_secrets(tmp_path: pathlib.Path) -> None:
    config = monitoring_config_from_mapping(
        {
            "integration": {
                "enabled": True,
                "mode": "mqtt",
                "interval_s": 2.5,
                "api": {
                    "url": "https://fms.example.invalid/state",
                    "data_format": "bitstring",
                    "token": "api-secret",
                },
                "mqtt": {
                    "host": "broker.example.invalid",
                    "topic": "warehouse/occupancy",
                    "username": "fms",
                    "password": "mqtt-secret",
                    "tls": True,
                    "qos": 1,
                    "retain": True,
                },
            }
        }
    )
    assert isinstance(config.integration, OutputIntegrationConfig)
    path = tmp_path / "monitoring.toml"
    save_monitoring_config(path, config)
    restored = load_monitoring_config(path)
    assert restored.integration == config.integration
    safe = monitoring_config_to_mapping(restored)["integration"]
    assert safe["api"]["token"] == ""
    assert safe["api"]["token_set"] is True
    assert safe["mqtt"]["password"] == ""
    assert safe["mqtt"]["password_set"] is True


def test_fms_output_uses_row_major_bits_and_marks_unknown_slots_invalid(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(
        config_path,
        monitoring_config_from_mapping(
            {"warehouse": {"rows": 2, "columns": 2, "start_tag_id": 1}}
        ),
    )
    app = WebUiApplication(
        config_path,
        "webui-token",
        database_path=tmp_path / "warehouse.db",
    )
    try:
        app.save_integration({"enabled": False, "mode": "api"})
        output = app.fms_output_status()
        assert output["slot_count"] == 4
        assert output["occupied_bits"] == "0000"
        assert output["valid_bits"] == "0000"
        json_payload = json.loads(app._output_payload("json")[0])  # noqa: SLF001
        assert json_payload["occupied_bits"] == output["occupied_bits"]
        assert json_payload["valid_bits"] == output["valid_bits"]
        assert json_payload["slot_count"] == output["slot_count"]
        assert app._output_payload("bitstring") == (b"0000", "text/plain; charset=utf-8")  # noqa: SLF001
    finally:
        app.close()


def test_integration_and_fms_routes_require_the_expected_credentials(
    tmp_path: pathlib.Path,
) -> None:
    config_path = tmp_path / "monitoring.toml"
    save_monitoring_config(config_path, monitoring_config_from_mapping({}))
    app = WebUiApplication(
        config_path,
        "webui-token",
        database_path=tmp_path / "warehouse.db",
        output_token="fms-output-token",
        camera_admin_token="camera-admin-token",
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        with pytest.raises(HTTPError) as error:
            urlopen(f"{base_url}/api/integration", timeout=3)
        assert error.value.code == 401

        login = Request(
            f"{base_url}/api/auth/login",
            data=json.dumps({"token": "webui-token"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(login, timeout=3) as response:
            web_cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        camera_login = Request(
            f"{base_url}/api/auth/camera/login",
            data=json.dumps({"token": "camera-admin-token"}).encode(),
            headers={"Content-Type": "application/json", "Cookie": web_cookie},
        )
        with urlopen(camera_login, timeout=3) as response:
            camera_cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        cookies = f"{web_cookie}; {camera_cookie}"

        save = Request(
            f"{base_url}/api/integration",
            data=json.dumps(
                {
                    "integration": {
                        "enabled": False,
                        "mode": "api",
                        "api": {
                            "url": "https://fms.example.invalid/state",
                            "token": "secret-token",
                        },
                        "mqtt": {},
                    }
                }
            ).encode(),
            headers={"Content-Type": "application/json", "Cookie": cookies},
        )
        with urlopen(save, timeout=3) as response:
            saved = json.loads(response.read())
        assert saved["integration"]["api"]["token"] == ""
        assert saved["integration"]["api"]["token_set"] is True

        integration = Request(f"{base_url}/api/integration", headers={"Cookie": cookies})
        with urlopen(integration, timeout=3) as response:
            body = json.loads(response.read())
        assert body["integration"]["api"]["url"] == "https://fms.example.invalid/state"
        assert body["status"]["enabled"] is False

        output = Request(
            f"{base_url}/api/v1/fms/occupancy-bits?format=bitstring",
            headers={"X-Output-Token": "fms-output-token"},
        )
        with urlopen(output, timeout=3) as response:
            assert response.read() == b""
            assert response.headers["Content-Type"] == "text/plain; charset=utf-8"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        app.close()


def test_output_publisher_posts_without_blocking_the_caller() -> None:
    received: list[tuple[str, bytes, str]] = []
    received_event = threading.Event()

    class CaptureHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            received.append(
                (
                    self.path,
                    self.rfile.read(length),
                    self.headers.get("Content-Type", ""),
                )
            )
            received_event.set()
            self.send_response(204)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            del format, args

    server = ThreadingHTTPServer(("127.0.0.1", 0), CaptureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    publisher = OutputPublisher(
        OutputIntegrationConfig(
            enabled=True,
            mode="api",
            interval_s=0.2,
            api_url=f"http://127.0.0.1:{server.server_port}/fms/state",
            api_data_format="bitstring",
        ),
        lambda data_format: (
            b"0101",
            "text/plain; charset=utf-8" if data_format == "bitstring" else "application/json",
        ),
    )
    try:
        publisher.start()
        assert received_event.wait(3.0)
        assert received[0] == (
            "/fms/state",
            b"0101",
            "text/plain; charset=utf-8",
        )
        deadline = time.monotonic() + 1.0
        while publisher.status()["published_count"] < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert publisher.status()["published_count"] >= 1
    finally:
        publisher.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
