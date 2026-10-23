"""Warehouse engine control is administrator-only and opt-in to the split app."""

from __future__ import annotations

import json
import threading
from http.client import HTTPConnection

from tunglam_apriltag.runtime.engine import EngineController
from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.http import WebUiThreadingHTTPServer, make_handler


def _request(port, method, path, *, payload=None, cookie=""):
    conn = HTTPConnection("127.0.0.1", port, timeout=3)
    headers = {"Content-Type": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    conn.request(
        method, path, json.dumps(payload).encode() if payload is not None else None, headers
    )
    response = conn.getresponse()
    raw = response.read()
    result = (response.status, response.getheaders(), json.loads(raw) if raw else {})
    conn.close()
    return result


def test_warehouse_http_engine_permissions(tmp_path) -> None:
    app = WebUiApplication(
        tmp_path / "config" / "warehouse.toml", "operator", camera_admin_token="admin"
    )
    engine = EngineController(app.start, app.suspend)
    server = WebUiThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, engine=engine))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port
    try:
        assert _request(port, "GET", "/api/engine")[0] == 401
        _, headers, _ = _request(port, "POST", "/api/auth/login", payload={"token": "operator"})
        operator_cookie = "; ".join(
            value.split(";", 1)[0] for key, value in headers if key.lower() == "set-cookie"
        )
        assert (
            _request(
                port, "POST", "/api/engine", payload={"enabled": True}, cookie=operator_cookie
            )[0]
            == 403
        )
        _, headers, _ = _request(port, "POST", "/api/auth/login", payload={"token": "admin"})
        admin_cookie = "; ".join(
            value.split(";", 1)[0] for key, value in headers if key.lower() == "set-cookie"
        )
        result = _request(
            port, "POST", "/api/engine", payload={"enabled": True}, cookie=admin_cookie
        )
        assert result[0] == 200
        assert result[2]["state"] == "RUNNING"
        assert (
            _request(port, "POST", "/api/engine", payload={"enabled": False}, cookie=admin_cookie)[
                2
            ]["state"]
            == "STOPPED"
        )
    finally:
        server.shutdown()
        server.server_close()
        app.close()
        thread.join(timeout=2)
