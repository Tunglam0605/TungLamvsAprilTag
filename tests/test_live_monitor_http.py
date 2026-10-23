"""End-to-end HTTP contract for isolated video-only service."""

from __future__ import annotations

import json
import threading
from http.cookiejar import CookieJar
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import pytest

from tunglam_apriltag.camera.config_persistence import MonitoringConfig
from tunglam_apriltag.camera.models import CameraConfig
from tunglam_apriltag.runtime.live_monitor import LiveMonitorService
from tunglam_apriltag.runtime.live_web import LiveMonitorHTTPServer, make_live_handler


@pytest.fixture
def live_http():
    config = MonitoringConfig(
        cameras=(
            CameraConfig(
                camera_id="cam3",
                label="Camera 3",
                source="rtsp://secret:secret@127.0.0.1/live",
                zone="A",
                role="live_monitor",
                ptz_enabled=True,
            ),
        )
    )
    manager = Mock()
    manager.status.return_value = [{"id": "cam3", "state": "streaming"}]
    app = LiveMonitorService(config, manager_factory=lambda _: manager)
    server = LiveMonitorHTTPServer(
        ("127.0.0.1", 0),
        make_live_handler(app, "operator-secret", "admin-secret"),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", manager
    server.shutdown()
    server.server_close()
    app.close()
    thread.join(timeout=2)


def _request(opener, url, path, payload=None, origin=None):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"} if data else {}
    if origin:
        headers["Origin"] = origin
    with opener.open(Request(url + path, data=data, headers=headers), timeout=3) as response:
        body = response.read()
        return response.status, json.loads(body) if body else {}


def test_live_http_auth_roles_and_runtime_toggle(live_http) -> None:
    url, manager = live_http
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    with pytest.raises(HTTPError) as exc:
        _request(opener, url, "/api/status")
    assert exc.value.code == 401
    _request(opener, url, "/api/auth/login", {"token": "operator-secret"})
    status, result = _request(opener, url, "/api/status")
    assert status == 200
    assert result["engine"]["state"] == "STOPPED"
    assert "secret:secret" not in json.dumps(result)
    with pytest.raises(HTTPError) as exc:
        _request(opener, url, "/api/engine", {"enabled": True})
    assert exc.value.code == 403

    admin = build_opener(HTTPCookieProcessor(CookieJar()))
    _request(admin, url, "/api/auth/login", {"token": "admin-secret"})
    _, result = _request(admin, url, "/api/engine", {"enabled": True})
    assert result["state"] == "RUNNING"
    manager.start.assert_called_once()
    _, result = _request(admin, url, "/api/engine", {"enabled": False})
    assert result["state"] == "STOPPED"
    manager.close.assert_called_once()


def test_live_http_rejects_cross_origin_and_invalid_engine_payload(live_http) -> None:
    url, manager = live_http
    admin = build_opener(HTTPCookieProcessor(CookieJar()))
    _request(admin, url, "/api/auth/login", {"token": "admin-secret"})
    with pytest.raises(HTTPError) as exc:
        _request(admin, url, "/api/engine", {"enabled": True}, "https://attacker.invalid")
    assert exc.value.code == 403
    with pytest.raises(HTTPError) as exc:
        _request(admin, url, "/api/engine", {"enabled": "yes"})
    assert exc.value.code == 400
    manager.start.assert_not_called()


def test_operator_signins_do_not_exhaust_admin_login_limit(live_http) -> None:
    url, _ = live_http
    for _ in range(6):
        operator = build_opener(HTTPCookieProcessor(CookieJar()))
        assert _request(operator, url, "/api/auth/login", {"token": "operator-secret"})[0] == 200
    admin = build_opener(HTTPCookieProcessor(CookieJar()))
    assert _request(admin, url, "/api/auth/login", {"token": "admin-secret"})[0] == 200
