"""HTTP routing tests for the WebUI authentication boundary."""

from __future__ import annotations

import json
import threading
from http import HTTPStatus
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from tunglam_apriltag.web.http import make_handler
from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE


class _AuthRoutingApplication:
    """Small application stub covering routes that only need session state."""

    def authorized(self, cookie: str | None) -> bool:
        return cookie == "webui_session=valid"


def _get(
    port: int,
    path: str,
    *,
    cookie: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    headers = {"Cookie": cookie} if cookie else {}
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def test_browser_pages_use_a_dedicated_login_route() -> None:
    app = _AuthRoutingApplication()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(app),  # type: ignore[arg-type]
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # A browser never sends the #/cameras fragment; the server receives GET /.
        status, headers, body = _get(server.server_port, "/")
        assert status == HTTPStatus.FOUND
        assert headers["Location"] == "/login"
        assert headers["Cache-Control"] == "no-store"
        assert body == b""

        status, _, body = _get(server.server_port, "/login")
        assert status == HTTPStatus.OK
        assert body == LOGIN_PAGE.encode("utf-8")

        status, headers, body = _get(
            server.server_port,
            "/login",
            cookie="webui_session=valid",
        )
        assert status == HTTPStatus.FOUND
        assert headers["Location"] == "/"
        assert body == b""

        status, _, body = _get(
            server.server_port,
            "/",
            cookie="webui_session=valid",
        )
        assert status == HTTPStatus.OK
        assert body == PAGE.encode("utf-8")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_assets_remain_public_while_api_remains_unauthorized() -> None:
    app = _AuthRoutingApplication()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(app),  # type: ignore[arg-type]
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, body = _get(server.server_port, "/assets/login.js")
        assert status == HTTPStatus.OK
        assert b'/api/auth/login' in body

        status, headers, body = _get(server.server_port, "/api/status")
        assert status == HTTPStatus.UNAUTHORIZED
        assert "Location" not in headers
        assert json.loads(body) == {"error": "Authentication required"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
