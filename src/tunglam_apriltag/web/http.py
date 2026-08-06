"""HTTP adapter for the AUBOT Vision application service."""

from __future__ import annotations

import json
import logging
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.assets import load_asset
from tunglam_apriltag.web.page_bundle import LOGIN_PAGE, PAGE

LOGGER = logging.getLogger(__name__)
CLIENT_DISCONNECT_ERRORS = (
    BrokenPipeError,
    ConnectionAbortedError,
    ConnectionResetError,
    TimeoutError,
)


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
        ) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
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

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path.startswith("/assets/"):
                asset_name = path.removeprefix("/assets/")
                asset = load_asset(asset_name)
                if asset is None:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {"error": "Asset not found"},
                    )
                else:
                    body, content_type = asset
                    self._send_bytes(HTTPStatus.OK, body, content_type)
                return
            if path in {"/api/v1/tags/status", "/api/v1/warehouse/status"}:
                if application.output_authorized(
                    self.headers.get("X-Output-Token"),
                ):
                    output = (
                        application.legacy_output_status()
                        if path == "/api/v1/tags/status"
                        else application.output_status()
                    )
                    self._send_json(HTTPStatus.OK, output)
                else:
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"error": "Output token required"},
                    )
                return
            if path == "/api/v1/fms/occupancy-bits":
                if not application.output_authorized(self.headers.get("X-Output-Token")):
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"error": "Output token required"},
                    )
                    return
                output = application.fms_output_status()
                requested_format = parse_qs(urlparse(self.path).query).get("format", ["json"])[0]
                if requested_format == "bitstring":
                    self._send_bytes(
                        HTTPStatus.OK,
                        str(output["occupied_bits"]).encode("ascii"),
                        "text/plain; charset=utf-8",
                    )
                elif requested_format == "json":
                    self._send_json(HTTPStatus.OK, output)
                else:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "format must be 'json' or 'bitstring'"},
                    )
                return
            if path == "/":
                page = PAGE if self._authorized() else LOGIN_PAGE
                self._send_bytes(
                    HTTPStatus.OK,
                    page.encode("utf-8"),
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
            if path.startswith(slot_prefix):
                if not self._require_authorized():
                    return
                slot = application.slot(unquote(path.removeprefix(slot_prefix)))
                if slot is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Slot not found"})
                else:
                    self._send_json(HTTPStatus.OK, slot)
                return
            if path == "/api/v1/events":
                if not self._require_authorized():
                    return
                query = parse_qs(urlparse(self.path).query)
                event_type = query.get("type", [None])[0]
                if event_type not in {None, "slot", "camera"}:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Unsupported event type"})
                    return
                try:
                    limit = int(query.get("limit", ["100"])[0])
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "limit must be an integer"})
                    return
                self._send_json(HTTPStatus.OK, {"events": application.events(event_type, limit)})
                return
            prefix = "/api/cameras/"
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
                scan_suffix = "/scan"
                if path.startswith(camera_prefix) and path.endswith(scan_suffix):
                    if not self._require_camera_authorized():
                        return
                    camera_id = unquote(path[len(camera_prefix) : -len(scan_suffix)])
                    self._send_json(
                        HTTPStatus.OK,
                        {"detections": application.scan_camera(camera_id)},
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
