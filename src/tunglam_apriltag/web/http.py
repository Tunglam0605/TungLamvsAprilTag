"""HTTP adapter for the AUBOT Vision application service."""

from __future__ import annotations

import json
import logging
import queue
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.assets import get_asset
from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE

LOGGER = logging.getLogger(__name__)
CLIENT_DISCONNECT_ERRORS = (
    BrokenPipeError,
    ConnectionAbortedError,
    ConnectionResetError,
    TimeoutError,
)
SSE_HEARTBEAT_SECONDS = 15.0


class WebUiThreadingHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server that never blocks startup on reverse DNS."""

    def server_bind(self) -> None:
        # HTTPServer.server_bind() performs socket.getfqdn(host) after binding.
        # Reverse DNS for 0.0.0.0 can stall indefinitely on some Windows
        # networks, while this application only needs the bound host and port.
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)
        self.closed = False

    def server_close(self) -> None:
        """Mark long-lived streams closed before releasing the listener."""
        self.closed = True
        super().server_close()


def make_handler(application: WebUiApplication) -> type[BaseHTTPRequestHandler]:
    """Create an HTTP handler bound to one application instance."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "TungLamAprilTagWebUI/1"

        def log_message(self, format: str, *args: object) -> None:
            LOGGER.info("%s - %s", self.address_string(), format % args)

        def _send_bytes(
            self,
            status: HTTPStatus,
            body: bytes,
            content_type: str,
            *,
            etag: str | None = None,
            cache_control: str = "no-store",
            content_encoding: str | None = None,
            vary: str | None = None,
        ) -> None:
            try:
                if etag and self.headers.get("If-None-Match") == etag:
                    self.send_response(HTTPStatus.NOT_MODIFIED)
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", cache_control)
                    if vary:
                        self.send_header("Vary", vary)
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Frame-Options", "DENY")
                    self.end_headers()
                    return
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache_control)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                if etag:
                    self.send_header("ETag", etag)
                if content_encoding:
                    self.send_header("Content-Encoding", content_encoding)
                if vary:
                    self.send_header("Vary", vary)
                self.end_headers()
                self.wfile.write(body)
            except CLIENT_DISCONNECT_ERRORS:
                return

        def _send_json(
            self,
            status: HTTPStatus,
            value: dict[str, Any],
            cookie: str | None = None,
        ) -> None:
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.end_headers()
                self.wfile.write(body)
            except CLIENT_DISCONNECT_ERRORS:
                return

        def _redirect(self, location: str) -> None:
            """Send a non-cacheable browser redirect without a response body."""
            try:
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.end_headers()
            except CLIENT_DISCONNECT_ERRORS:
                return

        def _json_body(self) -> dict[str, Any]:
            raw_length = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_length)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length") from exc
            if not 0 <= length <= 1_000_000:
                raise ValueError("Request body is too large")
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("Request body must be JSON") from exc
            if not isinstance(data, dict):
                raise ValueError("Request body must be an object")
            return data

        def _authorized(self) -> bool:
            return application.authorized(self.headers.get("Cookie"))

        def _require_authorized(self) -> bool:
            if self._authorized():
                return True
            self._send_json(
                HTTPStatus.UNAUTHORIZED,
                {"error": "Authentication required"},
            )
            return False

        def _camera_authorized(self) -> bool:
            return application.camera_authorized(self.headers.get("Cookie"))

        def _require_camera_authorized(self) -> bool:
            if self._camera_authorized():
                return True
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {
                    "error": "Camera configuration login required",
                    "code": "camera_admin_required",
                },
            )
            return False

        def _stream_mjpeg(self, camera_id: str) -> None:
            """Keep one low-latency preview connection open for a camera card."""
            if not application.add_preview_client(camera_id, 1):
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {"error": "Camera not found or disabled"},
                )
                return
            boundary = b"frame"
            try:
                # Abandoned MJPEG clients must not retain handler threads when
                # their TCP receive buffers stop accepting frames.
                self.connection.settimeout(5.0)
                self.send_response(HTTPStatus.OK)
                self.send_header(
                    "Content-Type",
                    "multipart/x-mixed-replace; boundary=frame",
                )
                self.send_header(
                    "Cache-Control",
                    "no-store, no-cache, must-revalidate",
                )
                self.send_header("Pragma", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.end_headers()
                last_jpeg_sequence: int | None = None
                last_legacy_jpeg: bytes | None = None
                while True:
                    snapshot = application.snapshot_for(camera_id)
                    if snapshot is None:
                        return
                    jpeg = snapshot.jpeg
                    if jpeg is None:
                        time.sleep(0.02)
                        continue
                    if snapshot.jpeg_sequence is not None:
                        if snapshot.jpeg_sequence == last_jpeg_sequence:
                            time.sleep(0.02)
                            continue
                    elif jpeg is last_legacy_jpeg:
                        time.sleep(0.02)
                        continue
                    last_jpeg_sequence = snapshot.jpeg_sequence
                    last_legacy_jpeg = jpeg
                    self.wfile.write(b"--" + boundary + b"\r\n")
                    self.wfile.write(b"Content-Type: image/jpeg\r\n")
                    self.wfile.write(
                        f"Content-Length: {len(jpeg)}\r\n\r\n".encode("ascii"),
                    )
                    self.wfile.write(jpeg)
                    self.wfile.write(b"\r\n")
                    self.wfile.flush()
            except CLIENT_DISCONNECT_ERRORS:
                return
            finally:
                application.add_preview_client(camera_id, -1)

        def _stream_status_events(self) -> None:
            """Stream real-time status updates using Server-Sent Events (SSE)."""
            cookie_header = self.headers.get("Cookie")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            events_queue = application.subscribe_status_events()
            try:
                initial = application.status()
                payload = json.dumps(initial, ensure_ascii=False, separators=(",", ":"))
                self.wfile.write(f"event: status\ndata: {payload}\n\n".encode())
                self.wfile.flush()

                while not getattr(self.server, "closed", False):
                    if not application.authorized(cookie_header):
                        break
                    try:
                        status = events_queue.get(timeout=SSE_HEARTBEAT_SECONDS)
                        payload = json.dumps(status, ensure_ascii=False, separators=(",", ":"))
                        self.wfile.write(f"event: status\ndata: {payload}\n\n".encode())
                        self.wfile.flush()
                    except queue.Empty:
                        # SSE comments are invisible to EventSource JavaScript;
                        # a named event can refresh the browser liveness clock.
                        self.wfile.write(b"event: heartbeat\ndata: {}\n\n")
                        self.wfile.flush()
            except CLIENT_DISCONNECT_ERRORS:
                return
            except Exception as exc:
                LOGGER.debug("SSE status stream ended: %s", exc)
                return
            finally:
                application.unsubscribe_status_events(events_queue)

        def do_GET(self) -> None:  # noqa: N802
            parsed_url = urlparse(self.path)
            path = parsed_url.path
            if path.startswith("/assets/"):
                asset_name = path.removeprefix("/assets/")
                asset = get_asset(asset_name)
                if asset is None:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": "Asset not found"},
                    )
                else:
                    accept_encoding = self.headers.get("Accept-Encoding", "")
                    use_gzip = "gzip" in accept_encoding and len(asset.gzip_body) < len(asset.body)
                    body = asset.gzip_body if use_gzip else asset.body
                    encoding = "gzip" if use_gzip else None
                    self._send_bytes(
                        HTTPStatus.OK,
                        body,
                        asset.content_type,
                        etag=asset.etag,
                        # Asset URLs are intentionally stable. Revalidate on every
                        # navigation so a deployment cannot leave browsers running
                        # stale JavaScript against a newer HTML/API contract. ETags
                        # still make unchanged assets a cheap HTTP 304 response.
                        cache_control="public, max-age=0, must-revalidate",
                        content_encoding=encoding,
                        vary="Accept-Encoding",
                    )
                return
            if path == "/login":
                if self._authorized():
                    self._redirect("/")
                    return
                self._send_bytes(
                    HTTPStatus.OK,
                    LOGIN_PAGE.encode("utf-8"),
                    "text/html; charset=utf-8",
                )
                return
            if path == "/":
                if not self._authorized():
                    self._redirect("/login")
                    return
                self._send_bytes(
                    HTTPStatus.OK,
                    PAGE.encode("utf-8"),
                    "text/html; charset=utf-8",
                )
                return
            if path == "/api/config":
                if self._require_authorized():
                    self._send_json(
                        HTTPStatus.OK,
                        application.config(
                            include_camera_sources=self._camera_authorized(),
                        ),
                    )
                return
            if path == "/api/integration":
                if not self._require_authorized() or not self._require_camera_authorized():
                    return
                self._send_json(HTTPStatus.OK, application.integration_config())
                return
            if path == "/api/auth/camera/status":
                if self._require_authorized():
                    self._send_json(
                        HTTPStatus.OK,
                        {"authorized": self._camera_authorized()},
                    )
                return
            if path in {"/api/v1/events/status", "/api/events"}:
                if self._require_authorized():
                    self._stream_status_events()
                return
            if path == "/api/status":
                if self._require_authorized():
                    self._send_json(HTTPStatus.OK, application.status())
                return
            if path == "/api/v1/cameras/health":
                if self._require_authorized():
                    self._send_json(HTTPStatus.OK, {"cameras": application.camera_health()})
                return
            if path == "/api/v1/metrics":
                if self._require_authorized():
                    self._send_json(HTTPStatus.OK, application.metrics())
                return
            if path == "/api/v1/slots":
                if self._require_authorized():
                    self._send_json(
                        HTTPStatus.OK, {"schema_version": 2, "slots": application.slots()}
                    )
                return
            slot_prefix = "/api/v1/slots/"
            slot_history_suffix = "/history"
            if path.startswith(slot_prefix) and path.endswith(slot_history_suffix):
                if not self._require_authorized():
                    return
                slot_id = unquote(path[len(slot_prefix) : -len(slot_history_suffix)])
                query = parse_qs(parsed_url.query)
                try:
                    history = application.slot_state_history(
                        slot_id,
                        limit=int(query.get("limit", ["20"])[0]),
                        offset=int(query.get("offset", ["0"])[0]),
                        state=query.get("state", [None])[0],
                    )
                except (TypeError, ValueError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, history)
                return
            if path.startswith(slot_prefix):
                if not self._require_authorized():
                    return
                slot = application.slot(unquote(path.removeprefix(slot_prefix)))
                if slot is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Slot not found"})
                else:
                    self._send_json(HTTPStatus.OK, slot)
                return
            prefix = "/api/cameras/"
            history_suffix = "/reference-history"
            if path.startswith(prefix) and path.endswith(history_suffix):
                if not self._require_authorized() or not self._require_camera_authorized():
                    return
                camera_id = unquote(path[len(prefix) : -len(history_suffix)])
                query = parse_qs(parsed_url.query)
                slot_id = query.get("slot_id", [""])[0]
                try:
                    tag_id = int(query.get("tag_id", [""])[0])
                    limit = int(query.get("limit", ["20"])[0])
                    offset = int(query.get("offset", ["0"])[0])
                    history = application.reference_relocation_history(
                        camera_id,
                        slot_id,
                        tag_id,
                        limit=limit,
                        offset=offset,
                    )
                except (TypeError, ValueError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, history)
                return
            relocation_image_prefix = "/api/reference-relocations/"
            relocation_image_suffix = "/image.jpg"
            if path.startswith(relocation_image_prefix) and path.endswith(
                relocation_image_suffix
            ):
                if not self._require_authorized() or not self._require_camera_authorized():
                    return
                raw_event_id = path[
                    len(relocation_image_prefix) : -len(relocation_image_suffix)
                ]
                try:
                    event_id = int(raw_event_id)
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid event ID"})
                    return
                jpeg = application.reference_relocation_image(event_id)
                if jpeg is None:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": "Relocation image not found or expired"},
                    )
                else:
                    self._send_bytes(HTTPStatus.OK, jpeg, "image/jpeg")
                return
            slot_history_image_prefix = "/api/slot-history/"
            slot_history_image_suffix = "/image.jpg"
            if path.startswith(slot_history_image_prefix) and path.endswith(
                slot_history_image_suffix
            ):
                if not self._require_authorized():
                    return
                raw_event_id = path[
                    len(slot_history_image_prefix) : -len(slot_history_image_suffix)
                ]
                try:
                    event_id = int(raw_event_id)
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid event ID"})
                    return
                jpeg = application.slot_state_history_image(event_id)
                if jpeg is None:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": "Slot history image not found or expired"},
                    )
                else:
                    self._send_bytes(HTTPStatus.OK, jpeg, "image/jpeg")
                return
            stream_suffix = "/stream.mjpg"
            if path.startswith(prefix) and path.endswith(stream_suffix):
                if not self._require_authorized():
                    return
                camera_id = unquote(path[len(prefix) : -len(stream_suffix)])
                self._stream_mjpeg(camera_id)
                return
            snapshot_suffix = "/snapshot.jpg"
            if path.startswith(prefix) and path.endswith(snapshot_suffix):
                if not self._require_authorized():
                    return
                camera_id = unquote(path[len(prefix) : -len(snapshot_suffix)])
                jpeg = application.source_jpeg_for(camera_id)
                if jpeg is None:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": "No recent camera frame"},
                    )
                else:
                    self._send_bytes(HTTPStatus.OK, jpeg, "image/jpeg")
                return
            debug_suffix = "/debug"
            if path.startswith(prefix) and path.endswith(debug_suffix):
                if not self._require_authorized() or not self._require_camera_authorized():
                    return
                camera_id = unquote(path[len(prefix) : -len(debug_suffix)])
                debug = application.camera_debug(camera_id)
                if debug is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Camera not found"})
                else:
                    self._send_json(HTTPStatus.OK, debug)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                payload = self._json_body()
                if path == "/api/auth/login":
                    try:
                        session_id = application.login(
                            payload.get("token"),
                            self.client_address[0],
                        )
                    except PermissionError as exc:
                        self._send_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            {"error": str(exc)},
                        )
                        return
                    if session_id is None:
                        self._send_json(
                            HTTPStatus.UNAUTHORIZED,
                            {"error": "Mã truy cập không đúng"},
                        )
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True},
                        application.cookie_header(session_id),
                    )
                    return
                if not self._require_authorized():
                    return
                if path == "/api/auth/camera/login":
                    try:
                        session_id = application.camera_login(
                            payload.get("token"),
                            self.client_address[0],
                        )
                    except PermissionError as exc:
                        self._send_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            {"error": str(exc), "code": "camera_admin_rate_limited"},
                        )
                        return
                    if session_id is None:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {
                                "error": "Camera configuration access code is incorrect",
                                "code": "invalid_camera_admin_token",
                            },
                        )
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True},
                        application.camera_cookie_header(session_id),
                    )
                    return
                if path == "/api/auth/logout":
                    application.logout(self.headers.get("Cookie"))
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True},
                        application.cookie_header("deleted", clear=True),
                    )
                    return
                if path == "/api/config":
                    changes_cameras = "cameras" in payload
                    if changes_cameras and not self._require_camera_authorized():
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        application.save_cameras(
                            payload,
                            include_camera_sources=self._camera_authorized(),
                        ),
                    )
                    return
                if path == "/api/integration":
                    if not self._require_camera_authorized():
                        return
                    self._send_json(HTTPStatus.OK, application.save_integration(payload))
                    return
                camera_prefix = "/api/cameras/"
                manual_reference_suffix = "/manual-reference"
                if path.startswith(camera_prefix) and path.endswith(
                    manual_reference_suffix
                ):
                    if not self._require_camera_authorized():
                        return
                    camera_id = unquote(
                        path[len(camera_prefix) : -len(manual_reference_suffix)]
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        application.manual_camera_reference(
                            camera_id,
                            str(payload.get("slot_id") or ""),
                            payload.get("tag_bounds"),
                        ),
                    )
                    return
                scan_suffix = "/scan"
                if path.startswith(camera_prefix) and path.endswith(scan_suffix):
                    if not self._require_camera_authorized():
                        return
                    camera_id = unquote(path[len(camera_prefix) : -len(scan_suffix)])
                    roi = payload.get("roi")
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "detections": (
                                application.scan_camera(camera_id, roi)
                                if roi is not None
                                else application.scan_camera(camera_id)
                            )
                        },
                    )
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception:
                LOGGER.exception("Unexpected WebUI request failure")
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": "Internal server error"},
                )

    return Handler
