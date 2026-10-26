"""HTTP acceptance checks for the isolated Warehouse-styled Live UI."""

from __future__ import annotations

import http.client
import json
import threading
from contextlib import contextmanager
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer

from tunglam_apriltag.runtime.live_web import make_live_handler


class FakeLiveService:
    def __init__(self):
        self.ptz_commands = []

    def ptz_move(self, camera_id, *, pan, tilt, zoom):
        self.ptz_commands.append(("move", camera_id, pan, tilt, zoom))

    def ptz_stop(self, camera_id):
        self.ptz_commands.append(("stop", camera_id))

    def status(self):
        return {
            "engine": {"state": "RUNNING", "error_code": None},
            "cameras": [
                {
                    "id": "camera-xuong-3",
                    "label": "Xưởng 3",
                    "zone": "xưởng",
                    "state": "online",
                    "fps": 14.0,
                    "has_frame": True,
                },
                {
                    "id": "camera-xuong-4",
                    "label": "Xưởng 4",
                    "zone": "xưởng",
                    "state": "online",
                    "fps": 10.0,
                    "has_frame": True,
                },
                {
                    "id": "camera-xuong-5",
                    "label": "Xưởng 5",
                    "zone": "xưởng",
                    "state": "offline",
                    "fps": 0.0,
                    "has_frame": False,
                },
            ],
        }

    def cameras(self):
        return [
            {"id": "camera-xuong-3", "label": "Xưởng 3", "ptz_enabled": True},
            {"id": "camera-xuong-4", "label": "Xưởng 4", "ptz_enabled": True},
            {"id": "camera-xuong-5", "label": "Xưởng 5", "ptz_enabled": True},
        ]

    def ptz_capabilities(self, camera_id):
        return {
            "available": camera_id != "camera-xuong-5",
            "pan_tilt": camera_id != "camera-xuong-5",
            "zoom": camera_id == "camera-xuong-3",
            "home": False,
            "presets": False,
            "reason": "onvif_unavailable" if camera_id == "camera-xuong-5" else None,
        }


@contextmanager
def live_server(service=None):
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        make_live_handler(service or FakeLiveService(), "test-operator-code", "test-admin-code"),
    )
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def request(port, method, path, payload=None, cookie=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    headers = {}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    connection.request(
        method, path, json.dumps(payload).encode() if payload is not None else None, headers
    )
    response = connection.getresponse()
    response_headers = response.getheaders()
    headers_out = dict(response_headers)
    headers_out["Set-Cookie"] = "; ".join(
        value for key, value in response_headers if key.lower() == "set-cookie"
    )
    result = (response.status, headers_out, response.read())
    connection.close()
    return result


class Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.classes = set()
        self.styles = []
        self.scripts = []
        self.images = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if values.get("id"):
            self.ids.add(values["id"])
        self.classes.update(values.get("class", "").split())
        if tag == "link" and values.get("rel") == "stylesheet":
            self.styles.append(values.get("href"))
        if tag == "script":
            self.scripts.append((values.get("src"), values.get("type")))
        if tag == "img":
            self.images.append(values.get("src"))


def test_live_entrypoint_uses_warehouse_shell_and_camera_grid():
    with live_server() as port:
        status, headers, body = request(port, "GET", "/")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    page = Elements()
    page.feed(body.decode())
    assert {"app-shell", "sidebar", "workspace", "camera-grid"} <= page.classes
    assert "/assets/app.css" in page.styles
    assert ("/assets/live-monitor.js", "module") in page.scripts
    assert "/assets/company-logo.png" in page.images
    assert {
        "camera-picker-toggle",
        "camera-picker-panel",
        "camera-picker-list",
        "camera-show-all",
        "camera-hide-all",
        "live-quality",
    } <= page.ids


def test_warehouse_shared_assets_served_only_from_explicit_allowlist():
    with live_server() as port:
        for path, mime in [
            ("/assets/app.css", "text/css"),
            ("/assets/camera-stream.js", "javascript"),
            ("/assets/ptz-controls.js", "javascript"),
            ("/assets/ptz-motion.js", "javascript"),
            ("/assets/live-monitor.js", "javascript"),
            ("/assets/live-adapter.js", "javascript"),
            ("/assets/i18n.js", "javascript"),
            ("/assets/company-logo.png", "image/png"),
            ("/assets/company-logo-light.jpg", "image/jpeg"),
        ]:
            status, headers, body = request(port, "GET", path)
            assert status == 200, path
            assert mime in headers["Content-Type"], path
            assert body, path
        status, _, _ = request(port, "GET", "/assets/../config/live.toml")
        assert status in {400, 404}


def test_live_api_stays_separately_authenticated_and_capability_driven():
    with live_server() as port:
        status, _, _ = request(port, "GET", "/api/status")
        assert status == 401
        status, headers, _ = request(
            port, "POST", "/api/auth/login", {"token": "test-operator-code"}
        )
        assert status == 200
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        assert cookie.startswith("live_monitor_session=")
        status, _, body = request(port, "GET", "/api/cameras", cookie=cookie)
        assert status == 200
        assert len(json.loads(body)["cameras"]) == 3
        status, _, body = request(
            port, "GET", "/api/cameras/camera-xuong-4/ptz/capabilities", cookie=cookie
        )
        assert status == 200
        assert json.loads(body)["zoom"] is False
        status, _, _ = request(port, "POST", "/api/engine", {"enabled": False}, cookie=cookie)
        assert status == 403


def test_ptz_move_and_stop_route_through_authenticated_live_service():
    service = FakeLiveService()
    with live_server(service) as port:
        status, _, _ = request(
            port,
            "POST",
            "/api/cameras/camera-xuong-3/ptz/move",
            {"pan": 0.2, "tilt": 0, "zoom": 0},
        )
        assert status == 401
        status, headers, _ = request(
            port, "POST", "/api/auth/login", {"token": "test-operator-code"}
        )
        assert status == 200
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        status, _, _ = request(
            port,
            "POST",
            "/api/cameras/camera-xuong-3/ptz/move",
            {"pan": 0.2, "tilt": -0.3, "zoom": 0},
            cookie,
        )
        assert status == 200
        status, _, _ = request(
            port,
            "POST",
            "/api/cameras/camera-xuong-3/ptz/stop",
            {},
            cookie,
        )
        assert status == 200
    assert service.ptz_commands == [
        ("move", "camera-xuong-3", 0.2, -0.3, 0),
        ("stop", "camera-xuong-3"),
    ]


def test_live_stream_admission_limits_concurrent_clients_per_camera():
    import time
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, Lock

    class SlowRegistrationService(FakeLiveService):
        def __init__(self):
            super().__init__()
            self._lock = Lock()
            self.entered = 0
            self.gate = Event()

        def add_preview_client(self, camera_id, delta, profile):
            if delta > 0:
                with self._lock:
                    self.entered += 1
                self.gate.wait(2.5)
                return False
            return True

    service = SlowRegistrationService()
    with live_server(service) as port:
        status, headers, _ = request(
            port, "POST", "/api/auth/login", {"token": "test-operator-code"}
        )
        assert status == 200
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        with ThreadPoolExecutor(max_workers=5) as pool:
            jobs = [
                pool.submit(
                    request, port, "GET", "/api/cameras/camera-xuong-3/stream.mjpg", cookie=cookie
                )
                for _ in range(4)
            ]
            deadline = time.monotonic() + 1.5
            while service.entered < 4 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert service.entered == 4
            overflow = pool.submit(
                request,
                port,
                "GET",
                "/api/cameras/camera-xuong-3/stream.mjpg",
                cookie=cookie,
            )
            try:
                result = overflow.result(timeout=0.8)
                assert result[0] == 429
            finally:
                service.gate.set()
            assert all(job.result(timeout=3)[0] == 404 for job in jobs)
    assert service.entered == 4


def test_live_mjpeg_uses_requested_quality_and_releases_same_profile():
    from types import SimpleNamespace

    class OneFrameService(FakeLiveService):
        def __init__(self):
            super().__init__()
            self.calls = []
            self.state = "RUNNING"
            self.engine = SimpleNamespace(status=lambda: {"state": self.state})

        def add_preview_client(self, camera_id, delta, profile):
            self.calls.append(("viewer", delta, profile))
            return True

        def snapshot_for(self, camera_id, profile):
            self.calls.append(("frame", profile))
            self.state = "STOPPED"
            return SimpleNamespace(jpeg=bytes([255, 216, 255, 217]), jpeg_sequence=1)

    for query, profile in (("live", "live"), ("smooth", "smooth"), ("invalid", "high")):
        service = OneFrameService()
        with live_server(service) as port:
            status, headers, _ = request(
                port, "POST", "/api/auth/login", {"token": "test-operator-code"}
            )
            assert status == 200
            cookie = headers["Set-Cookie"].split(";", 1)[0]
            status, _, data = request(
                port,
                "GET",
                f"/api/cameras/camera-xuong-3/stream.mjpg?quality={query}",
                cookie=cookie,
            )
        assert status == 200
        assert b"Content-Type: image/jpeg" in data
        assert service.calls == [
            ("viewer", 1, profile),
            ("frame", profile),
            ("viewer", -1, profile),
        ]
