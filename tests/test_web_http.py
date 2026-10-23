"""HTTP routing tests for the WebUI authentication boundary."""

from __future__ import annotations

import json
import threading
from http import HTTPStatus
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from tunglam_apriltag.web.http import make_handler
from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE, PUBLIC_HISTORY_PAGE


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


def test_guest_history_has_a_separate_public_read_only_surface() -> None:
    class GuestHistoryApplication(_AuthRoutingApplication):
        def public_history_index(self) -> dict[str, object]:
            return {
                "warehouse": {"name": "Kho VP", "rows": 1, "columns": 1},
                "slots": [{"id": "R01C01", "row": 1, "column": 1}],
            }

        def public_slot_state_history(
            self,
            slot_id: str,
            *,
            limit: int,
            offset: int,
            state: str | None,
        ) -> dict[str, object]:
            if not 0 <= offset <= 10_000:
                raise ValueError("Offset must be between 0 and 10000")
            assert (slot_id, limit, offset, state) == ("R01C01", 20, 0, None)
            return {
                "slot_id": slot_id,
                "total_count": 1,
                "events": [
                    {
                        "occurred_at": 1_000.0,
                        "state": "EMPTY",
                        "previous_state": "OCCUPIED",
                        "reason": "confirmed",
                        "has_image": True,
                    }
                ],
            }

    app = GuestHistoryApplication()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(app),  # type: ignore[arg-type]
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, headers, body = _get(server.server_port, "/history")
        assert status == HTTPStatus.OK
        assert headers["Cache-Control"] == "no-store"
        assert "default-src 'self'" in headers["Content-Security-Policy"]
        assert headers["Referrer-Policy"] == "no-referrer"
        assert "camera=()" in headers["Permissions-Policy"]
        assert body == PUBLIC_HISTORY_PAGE.encode("utf-8")

        status, _, body = _get(server.server_port, "/assets/public-history.js")
        assert status == HTTPStatus.OK
        assert b"/api/public/v1/history-index" in body

        status, _, body = _get(server.server_port, "/assets/public-history.css")
        assert status == HTTPStatus.OK
        assert b".history-event" in body

        status, _, body = _get(server.server_port, "/api/public/v1/history-index")
        assert status == HTTPStatus.OK
        assert json.loads(body)["slots"][0]["id"] == "R01C01"

        status, _, body = _get(
            server.server_port,
            "/api/public/v1/slots/R01C01/history?limit=20&offset=0",
        )
        assert status == HTTPStatus.OK
        event = json.loads(body)["events"][0]
        assert event["state"] == "EMPTY"
        assert "camera_id" not in event
        assert "tag_id" not in event
        assert "diagnostics" not in event
        assert "id" not in event

        status, _, body = _get(
            server.server_port,
            "/api/public/v1/slots/R01C01/history?offset=9223372036854775808",
        )
        assert status == HTTPStatus.BAD_REQUEST
        assert "Offset must be between" in json.loads(body)["error"]

        # The original evidence-image route remains private even though the
        # public event indicates that authenticated evidence is available.
        status, _, _ = _get(server.server_port, "/api/slot-history/7/image.jpg")
        assert status == HTTPStatus.UNAUTHORIZED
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


def test_adaptive_reference_evidence_requires_camera_admin_access() -> None:
    class AdaptiveReferenceApplication(_AuthRoutingApplication):
        def camera_authorized(self, cookie: str | None) -> bool:
            return cookie == "webui_session=valid"

        def adaptive_reference_inspection(self, *, slot_id: str | None = None) -> dict[str, object]:
            assert slot_id == "R01C01"
            return {
                "references": [
                    {
                        "reference_id": "ref-1",
                        "slot_id": "R01C01",
                        "camera_id": "cam-a",
                        "samples": 5,
                        "thumbnail_count": 2,
                    }
                ]
            }

        def adaptive_reference_thumbnail(self, reference_id: str, index: int) -> bytes | None:
            assert (reference_id, index) == ("ref-1", 1)
            return b"roi-thumbnail"

    app = AdaptiveReferenceApplication()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, _ = _get(server.server_port, "/api/adaptive-references?slot_id=R01C01")
        assert status == HTTPStatus.UNAUTHORIZED

        status, _, body = _get(
            server.server_port,
            "/api/adaptive-references?slot_id=R01C01",
            cookie="webui_session=valid",
        )
        assert status == HTTPStatus.OK
        assert json.loads(body)["references"][0]["thumbnail_count"] == 2

        status, headers, body = _get(
            server.server_port,
            "/api/adaptive-references/ref-1/thumbnails/1.jpg",
            cookie="webui_session=valid",
        )
        assert status == HTTPStatus.OK
        assert headers["Content-Type"] == "image/jpeg"
        assert body == b"roi-thumbnail"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_authenticated_slot_history_forwards_date_range_filters() -> None:
    class SlotHistoryApplication(_AuthRoutingApplication):
        def slot_state_history(
            self,
            slot_id: str,
            *,
            limit: int,
            offset: int,
            state: str | None,
            start_at: float | None,
            end_at: float | None,
        ) -> dict[str, object]:
            assert (slot_id, limit, offset, state, start_at, end_at) == (
                "R01C01",
                20,
                0,
                None,
                100.0,
                200.0,
            )
            return {"total_count": 0, "events": []}

    app = SlotHistoryApplication()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_handler(app),  # type: ignore[arg-type]
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, _, body = _get(
            server.server_port,
            "/api/v1/slots/R01C01/history?start_at=100&end_at=200",
            cookie="webui_session=valid",
        )
        assert status == HTTPStatus.OK
        assert json.loads(body) == {"total_count": 0, "events": []}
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
