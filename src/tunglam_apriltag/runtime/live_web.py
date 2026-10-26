"""Small authenticated HTTP API for live video; no warehouse routes or state."""

from __future__ import annotations

import json
import logging
import socket
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from tunglam_apriltag.camera.preview import normalize_preview_profile
from tunglam_apriltag.runtime.live_monitor import LiveConfigConflict, LiveMonitorService
from tunglam_apriltag.runtime.live_page import LIVE_PAGE
from tunglam_apriltag.web.assets import WEB_ASSETS_DIR
from tunglam_apriltag.web.preview_stream_limit import PreviewStreamLimiter
from tunglam_apriltag.web.security import SessionStore

LOGGER = logging.getLogger(__name__)
MAX_STREAM_CLIENTS_PER_CAMERA = 4
_DISCONNECTED = (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, TimeoutError)

# Live may load only the shared viewer dependencies, never the whole Warehouse application.
_LIVE_ASSETS = {
    "app.css": "text/css; charset=utf-8",
    "live-monitor.css": "text/css; charset=utf-8",
    "live-monitor.js": "text/javascript; charset=utf-8",
    "live-admin.js": "text/javascript; charset=utf-8",
    "live-adapter.js": "text/javascript; charset=utf-8",
    "i18n.js": "text/javascript; charset=utf-8",
    "camera-stream.js": "text/javascript; charset=utf-8",
    "ptz-controls.js": "text/javascript; charset=utf-8",
    "ptz-motion.js": "text/javascript; charset=utf-8",
    "detection-overlay.js": "text/javascript; charset=utf-8",
    "api.js": "text/javascript; charset=utf-8",
    "company-logo.png": "image/png",
    "company-logo-light.jpg": "image/jpeg",
}


class LiveMonitorHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_close(self) -> None:
        self.closed = True
        super().server_close()


def make_live_handler(
    service: LiveMonitorService,
    operator_token: str,
    admin_token: str,
    session_seconds: int = 1800,
) -> type[BaseHTTPRequestHandler]:
    """Bind an isolated session namespace and role-gated live API."""
    if not operator_token or not admin_token or operator_token == admin_token:
        raise ValueError("Live-monitor operator and admin tokens must be different")
    sessions = SessionStore(
        (operator_token, admin_token), session_seconds, cookie_name="live_monitor_session"
    )
    admins = SessionStore(
        admin_token, session_seconds, cookie_name="live_monitor_admin_session", sliding=False
    )
    preview_limiter = PreviewStreamLimiter(MAX_STREAM_CLIENTS_PER_CAMERA)

    class Handler(BaseHTTPRequestHandler):
        server_version = "TungLamLiveMonitor/1"

        def log_message(self, format: str, *args: object) -> None:
            LOGGER.info("%s - %s", self.address_string(), format % args)

        def _send(self, status: HTTPStatus, payload: bytes, content_type: str, *, cookies=()):
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; img-src 'self' data:; script-src 'self'; "
                    "style-src 'self'; connect-src 'self'; object-src 'none'; "
                    "frame-ancestors 'none'; base-uri 'none'",
                )
                for cookie in cookies:
                    self.send_header("Set-Cookie", cookie)
                self.end_headers()
                self.wfile.write(payload)
            except _DISCONNECTED:
                return

        def _json(self, status: HTTPStatus, body: dict[str, Any], *, cookies=()):
            self._send(
                status,
                json.dumps(body, ensure_ascii=False).encode(),
                "application/json; charset=utf-8",
                cookies=cookies,
            )

        def _authed(self, *, admin: bool = False) -> bool:
            cookie = self.headers.get("Cookie")
            if not sessions.authorized(cookie):
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "Login required"})
                return False
            if admin and not admins.authorized(cookie):
                self._json(HTTPStatus.FORBIDDEN, {"error": "Administrator required"})
                return False
            return True

        def _body(self, *, max_bytes: int = 8192) -> dict[str, Any]:
            if self.headers.get("Content-Type", "").split(";", 1)[0].lower() != "application/json":
                raise ValueError("JSON Content-Type required")
            origin = self.headers.get("Origin")
            if origin:
                parsed = urlparse(origin)
                if (
                    parsed.scheme not in ("http", "https")
                    or parsed.netloc.lower() != self.headers.get("Host", "").lower()
                ):
                    raise PermissionError("Cross-origin action rejected")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= max_bytes:
                raise ValueError("Invalid JSON body length")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("JSON object required")
            return payload

        def _camera_id(self, path: str, suffix: str) -> str | None:
            prefix = "/api/cameras/"
            if path.startswith(prefix) and path.endswith(suffix):
                camera_id = unquote(path[len(prefix) : -len(suffix)])
                if camera_id and "/" not in camera_id:
                    return camera_id
            return None

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/":
                return self._send(HTTPStatus.OK, LIVE_PAGE.encode(), "text/html; charset=utf-8")
            if path.startswith("/assets/"):
                asset_name = path.removeprefix("/assets/")
                mime = _LIVE_ASSETS.get(asset_name)
                if mime is None:
                    return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return self._send(HTTPStatus.OK, (WEB_ASSETS_DIR / asset_name).read_bytes(), mime)
            if not self._authed():
                return
            if path == "/api/me":
                return self._json(
                    HTTPStatus.OK,
                    {"role": "admin" if admins.authorized(self.headers.get("Cookie")) else "viewer"},
                )
            if path == "/api/admin/cameras":
                if not self._authed(admin=True):
                    return
                return self._json(HTTPStatus.OK, service.admin_cameras())
            if path == "/api/status":
                result = service.status()
                result["admin"] = admins.authorized(self.headers.get("Cookie"))
                return self._json(HTTPStatus.OK, result)
            if path == "/api/cameras":
                return self._json(HTTPStatus.OK, {"cameras": service.cameras()})
            camera_id = self._camera_id(path, "/stream.mjpg")
            if camera_id is not None:
                requested = parse_qs(urlparse(self.path).query).get("quality", [None])[0]
                return self._stream(camera_id, normalize_preview_profile(requested))
            camera_id = self._camera_id(path, "/ptz/capabilities")
            if camera_id is not None:
                try:
                    return self._json(HTTPStatus.OK, service.ptz_capabilities(camera_id))
                except (LookupError, ValueError, RuntimeError):
                    return self._json(HTTPStatus.CONFLICT, {"error": "PTZ unavailable"})
            return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def _stream(self, camera_id: str, profile: str) -> None:
            if not preview_limiter.acquire(camera_id):
                return self._json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": "Too many concurrent viewers for this camera"},
                )
            try:
                accepted = service.add_preview_client(camera_id, 1, profile)
            except Exception:
                preview_limiter.release(camera_id)
                raise
            if not accepted:
                preview_limiter.release(camera_id)
                return self._json(HTTPStatus.NOT_FOUND, {"error": "Stream unavailable"})
            try:
                self.connection.settimeout(5)
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 512 * 1024)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                previous_sequence = None
                previous_jpeg = None
                while service.engine.status()["state"] == "RUNNING":
                    if not sessions.authorized(self.headers.get("Cookie")):
                        break
                    frame = service.snapshot_for(camera_id, profile)
                    if frame is None:
                        break
                    jpeg = frame.jpeg
                    sequence = frame.jpeg_sequence
                    if (
                        jpeg is None
                        or (sequence is not None and sequence == previous_sequence)
                        or (sequence is None and jpeg is previous_jpeg)
                    ):
                        time.sleep(0.03)
                        continue
                    previous_sequence, previous_jpeg = sequence, jpeg
                    self.wfile.write(
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpeg)).encode()
                        + b"\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                    self.wfile.flush()
            except _DISCONNECTED:
                return
            finally:
                try:
                    service.add_preview_client(camera_id, -1, profile)
                finally:
                    preview_limiter.release(camera_id)

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                payload = self._body(max_bytes=262144 if path == "/api/admin/cameras" else 8192)
                if path == "/api/auth/login":
                    token = payload.get("token")
                    session = sessions.login(token, self.client_address[0])
                    if session is None:
                        return self._json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid credentials"})
                    # An operator login must not count as an admin brute-force
                    # attempt and eventually lock the shared remote IP.
                    elevated = (
                        admins.login(token, self.client_address[0])
                        if admins.matches(token)
                        else None
                    )
                    return self._json(
                        HTTPStatus.OK,
                        {"ok": True, "admin": bool(elevated)},
                        cookies=(
                            sessions.cookie_header(session),
                            admins.cookie_header(elevated or "deleted", clear=not bool(elevated)),
                        ),
                    )
                if not self._authed():
                    return
                if path == "/api/auth/admin/unlock":
                    session = admins.login(payload.get("token"), self.client_address[0])
                    if session is None:
                        return self._json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid credentials"})
                    return self._json(
                        HTTPStatus.OK, {"ok": True, "admin": True},
                        cookies=(admins.cookie_header(session),),
                    )
                if path == "/api/auth/admin/lock":
                    admins.logout(self.headers.get("Cookie"))
                    return self._json(
                        HTTPStatus.OK, {"ok": True, "admin": False},
                        cookies=(admins.cookie_header("deleted", clear=True),),
                    )
                if path == "/api/auth/logout":
                    cookie = self.headers.get("Cookie")
                    sessions.logout(cookie)
                    admins.logout(cookie)
                    return self._json(
                        HTTPStatus.OK,
                        {"ok": True},
                        cookies=(
                            sessions.cookie_header("deleted", clear=True),
                            admins.cookie_header("deleted", clear=True),
                        ),
                    )
                if path == "/api/admin/cameras":
                    if not self._authed(admin=True):
                        return
                    if "revision" not in payload or "cameras" not in payload:
                        raise ValueError("Revision and cameras required")
                    return self._json(
                        HTTPStatus.OK,
                        service.save_admin_cameras(
                            payload["cameras"], expected_revision=payload["revision"]
                        ),
                    )
                if path == "/api/engine":
                    if not self._authed(admin=True):
                        return
                    if type(payload.get("enabled")) is not bool:
                        raise ValueError("enabled must be boolean")
                    return self._json(
                        HTTPStatus.OK,
                        service.start() if payload["enabled"] else service.stop(),
                    )
                camera_id = self._camera_id(path, "/ptz/move")
                if camera_id is not None:
                    service.ptz_move(
                        camera_id,
                        pan=payload.get("pan", 0),
                        tilt=payload.get("tilt", 0),
                        zoom=payload.get("zoom", 0),
                    )
                    return self._json(HTTPStatus.OK, {"ok": True})
                camera_id = self._camera_id(path, "/ptz/stop")
                if camera_id is not None:
                    service.ptz_stop(camera_id)
                    return self._json(HTTPStatus.OK, {"ok": True})
                return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except PermissionError:
                return self._json(HTTPStatus.FORBIDDEN, {"error": "Origin not allowed"})
            except (ValueError, TypeError, json.JSONDecodeError):
                return self._json(HTTPStatus.BAD_REQUEST, {"error": "Invalid request"})
            except LookupError:
                return self._json(HTTPStatus.NOT_FOUND, {"error": "Camera not found"})
            except LiveConfigConflict:
                return self._json(
                    HTTPStatus.CONFLICT, {"error": "Camera settings changed; reload before saving"}
                )
            except RuntimeError:
                return self._json(HTTPStatus.CONFLICT, {"error": "Engine unavailable"})
            except Exception:
                LOGGER.exception("Live monitor request failed")
                return self._json(HTTPStatus.BAD_GATEWAY, {"error": "Camera operation failed"})

    return Handler
