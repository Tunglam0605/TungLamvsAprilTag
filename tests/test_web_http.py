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
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    headers = {"Cookie": cookie} if cookie else {}
    if extra_headers:
        headers.update(extra_headers)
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


def test_relocation_history_and_image_require_camera_admin_access() -> None:
    class HistoryApplication(_AuthRoutingApplication):
        def camera_authorized(self, cookie: str | None) -> bool:
            return cookie == "webui_session=valid"

        def reference_relocation_history(
            self,
            camera_id: str,
            slot_id: str,
            tag_id: int,
            *,
            limit: int,
            offset: int,
        ) -> dict[str, object]:
            assert (camera_id, slot_id, tag_id, limit, offset) == (
                "gate-a",
                "A01",
                4,
                20,
                0,
            )
            return {"total_count": 1, "events": [{"id": 7}]}

        def reference_relocation_image(self, event_id: int) -> bytes | None:
            assert event_id == 7
            return b"jpeg-evidence"

    app = HistoryApplication()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(app),  # type: ignore[arg-type]
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        history_path = (
            "/api/cameras/gate-a/reference-history?slot_id=A01&tag_id=4"
        )
        status, _, _ = _get(server.server_port, history_path)
        assert status == HTTPStatus.UNAUTHORIZED

        status, headers, body = _get(
            server.server_port,
            history_path,
            cookie="webui_session=valid",
        )
        assert status == HTTPStatus.OK
        assert headers["Content-Type"] == "application/json; charset=utf-8"
        assert json.loads(body)["total_count"] == 1

        status, headers, body = _get(
            server.server_port,
            "/api/reference-relocations/7/image.jpg",
            cookie="webui_session=valid",
        )
        assert status == HTTPStatus.OK
        assert headers["Content-Type"] == "image/jpeg"
        assert body == b"jpeg-evidence"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_assets_support_gzip_and_etag_caching() -> None:
    import gzip
    app = _AuthRoutingApplication()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(app),  # type: ignore[arg-type]
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Request without compression
        status, headers, body = _get(server.server_port, "/assets/app.js")
        assert status == HTTPStatus.OK
        assert "ETag" in headers
        assert "Content-Encoding" not in headers
        assert headers["Cache-Control"] == "public, max-age=0, must-revalidate"
        assert headers["Vary"] == "Accept-Encoding"
        etag = headers["ETag"]

        # Request with gzip
        status_gz, headers_gz, body_gz = _get(
            server.server_port,
            "/assets/app.js",
            extra_headers={"Accept-Encoding": "gzip, deflate"},
        )
        assert status_gz == HTTPStatus.OK
        assert headers_gz["Content-Encoding"] == "gzip"
        assert headers_gz["ETag"] == etag
        assert headers_gz["Vary"] == "Accept-Encoding"
        decompressed = gzip.decompress(body_gz)
        assert decompressed == body

        # Request with If-None-Match cache hit
        status_304, headers_304, body_304 = _get(
            server.server_port,
            "/assets/app.js",
            extra_headers={"If-None-Match": etag},
        )
        assert status_304 == HTTPStatus.NOT_MODIFIED
        assert headers_304["ETag"] == etag
        assert headers_304["Cache-Control"] == "public, max-age=0, must-revalidate"
        assert headers_304["Vary"] == "Accept-Encoding"
        assert body_304 == b""
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
