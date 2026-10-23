"""Integration and unit tests for Server-Sent Events (SSE) status stream."""

from __future__ import annotations

import http.client
import json
import threading
from http import HTTPStatus
from pathlib import Path

import pytest

from tunglam_apriltag.web import http as web_http
from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.http import WebUiThreadingHTTPServer, make_handler


@pytest.fixture
def running_server(tmp_path: Path):
    config_path = tmp_path / "monitoring.toml"
    config_path.write_text(
        """
[camera]
camera_read_timeout_s = 5.0

[warehouse]
configured = true
name = "Kho Test SSE"
rows = 2
columns = 2
family = "tag36h11"
        """.strip(),
        encoding="utf-8",
    )
    app = WebUiApplication(
        config_path,
        token="operator-token",
        camera_admin_token="admin-token",
    )
    server = WebUiThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    server.closed = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    try:
        yield app, port
    finally:
        server.shutdown()
        server.server_close()
        app.close()


def test_sse_endpoint_requires_auth(running_server: tuple[WebUiApplication, int]) -> None:
    _, port = running_server
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    conn.request("GET", "/api/v1/events/status")
    response = conn.getresponse()
    assert response.status == HTTPStatus.UNAUTHORIZED
    conn.close()


def test_sse_endpoint_streams_status_events(
    running_server: tuple[WebUiApplication, int],
) -> None:
    app, port = running_server
    # Create an active session
    session_id = app.login("operator-token", "127.0.0.1")
    assert session_id is not None
    cookie = app.cookie_header(session_id)

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    conn.request(
        "GET",
        "/api/v1/events/status",
        headers={"Cookie": cookie.split(";")[0]},
    )
    response = conn.getresponse()
    assert response.status == HTTPStatus.OK
    assert "text/event-stream" in (response.getheader("Content-Type") or "")

    # Read initial event from stream
    # Read chunk line by line
    initial_event_lines: list[str] = []
    for _ in range(4):
        line = response.fp.readline().decode("utf-8")
        if not line:
            break
        initial_event_lines.append(line.strip())
        if line == "\n" or line == "\r\n":
            break

    full_chunk = "\n".join(initial_event_lines)
    assert "event: status" in full_chunk
    assert "data: " in full_chunk

    # Verify JSON content
    data_line = next(item for item in initial_event_lines if item.startswith("data: "))
    payload = json.loads(data_line[6:])
    assert payload["warehouse"]["rows"] == 2
    assert payload["warehouse"]["columns"] == 2

    # Now simulate a push notification from app
    app.notify_status_subscribers()

    second_event_lines: list[str] = []
    for _ in range(4):
        line = response.fp.readline().decode("utf-8")
        if not line:
            break
        second_event_lines.append(line.strip())
        if line == "\n" or line == "\r\n":
            break

    full_chunk2 = "\n".join(second_event_lines)
    assert "event: status" in full_chunk2
    assert "data: " in full_chunk2

    conn.close()


def test_sse_emits_browser_visible_heartbeat(
    running_server: tuple[WebUiApplication, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, port = running_server
    monkeypatch.setattr(web_http, "SSE_HEARTBEAT_SECONDS", 0.01)
    session_id = app.login("operator-token", "127.0.0.1")
    assert session_id is not None

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    conn.request(
        "GET",
        "/api/v1/events/status",
        headers={"Cookie": app.cookie_header(session_id).split(";")[0]},
    )
    response = conn.getresponse()
    assert response.status == HTTPStatus.OK

    initial_lines = []
    while True:
        line = response.fp.readline().decode("utf-8")
        initial_lines.append(line)
        if line in {"\n", "\r\n", ""}:
            break
    assert any(line.startswith("event: status") for line in initial_lines)

    heartbeat_lines = []
    while True:
        line = response.fp.readline().decode("utf-8")
        heartbeat_lines.append(line)
        if line in {"\n", "\r\n", ""}:
            break
    assert "event: heartbeat\n" in heartbeat_lines
    assert "data: {}\n" in heartbeat_lines
    conn.close()


def test_open_admin_sse_downgrades_immediately_after_elevation_is_revoked(
    running_server: tuple[WebUiApplication, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, port = running_server
    raw_status = {
        "version": "test",
        "cameras": [
            {
                "id": "camera-a",
                "label": "Camera A",
                "zone": "Kho",
                "enabled": True,
                "state": "online",
                "fps": 15.0,
                "detector_backend": "native-cpp",
                "overlay": {
                    "frame_width": 100,
                    "frame_height": 100,
                    "detections": [],
                },
            }
        ],
        "warehouse": {
            "rows": 1,
            "columns": 1,
            "matrix": [["EMPTY"]],
            "state_age_s": [[1.0]],
        },
    }

    def status(*, include_diagnostics: bool = False):
        return app.project_status(
            raw_status,
            include_diagnostics=include_diagnostics,
        )

    monkeypatch.setattr(app, "status", status)
    login = app.login_with_role("admin-token", "127.0.0.1")
    assert login is not None
    primary_session, admin_session, role = login
    assert role == "admin"
    cookie = "; ".join(
        (
            app.cookie_header(primary_session).split(";", 1)[0],
            app.camera_cookie_header(admin_session).split(";", 1)[0],
        )
    )

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    connection.request(
        "GET",
        "/api/v1/events/status",
        headers={"Cookie": cookie},
    )
    response = connection.getresponse()
    assert response.status == HTTPStatus.OK

    initial_payload = _read_status_event(response)
    assert initial_payload["cameras"][0]["detector_backend"] == "native-cpp"

    app.camera_logout(cookie)
    app.notify_status_subscribers(raw_status)
    downgraded_payload = _read_status_event(response)
    assert "detector_backend" not in downgraded_payload["cameras"][0]
    connection.close()


def _read_status_event(response: http.client.HTTPResponse) -> dict[str, object]:
    lines: list[str] = []
    while True:
        line = response.fp.readline().decode("utf-8")
        if line in {"\n", "\r\n", ""}:
            break
        lines.append(line.rstrip("\r\n"))
    assert "event: status" in lines
    data_line = next(line for line in lines if line.startswith("data: "))
    return json.loads(data_line[6:])
