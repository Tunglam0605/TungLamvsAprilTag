"""HTTP contract tests for the local guest/operator/admin permission model."""

from __future__ import annotations

import json
import threading
from http import HTTPStatus
from http.client import HTTPConnection
from pathlib import Path

import pytest

from tunglam_apriltag.web.application import WebUiApplication
from tunglam_apriltag.web.http import WebUiThreadingHTTPServer, make_handler
from tunglam_apriltag.web.security import CAMERA_ADMIN_COOKIE, SESSION_COOKIE

GUEST_CAPABILITIES = ["public_history.read"]
OPERATOR_CAPABILITIES = GUEST_CAPABILITIES + [
    "monitor.read",
    "video.read",
    "camera.ptz",
    "history.full_read",
    "qualification.read",
    "qualification.write",
]
ADMIN_CAPABILITIES = OPERATOR_CAPABILITIES + [
    "warehouse.write",
    "camera.configure",
    "camera.reference",
    "camera.debug",
    "integration.read",
    "integration.write",
    "admin.lock",
]


def _request(
    port: int,
    method: str,
    path: str,
    *,
    payload: dict[str, object] | None = None,
    cookie: str | None = None,
    content_type: str = "application/json",
    origin: str | None = None,
) -> tuple[int, list[tuple[str, str]], dict[str, object]]:
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": content_type}
    if cookie:
        headers["Cookie"] = cookie
    if origin:
        headers["Origin"] = origin
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        response_body = response.read()
        decoded = json.loads(response_body) if response_body else {}
        return response.status, response.getheaders(), decoded
    finally:
        connection.close()


def _set_cookies(headers: list[tuple[str, str]]) -> list[str]:
    return [value for name, value in headers if name.lower() == "set-cookie"]


def _cookie_pair(set_cookie: str) -> str:
    return set_cookie.split(";", 1)[0]


def test_guest_operator_and_admin_http_permissions(tmp_path: Path) -> None:
    config_path = tmp_path / "config" / "monitoring.toml"
    application = WebUiApplication(
        config_path,
        "operator-token",
        camera_admin_token="admin-token",
    )
    server = WebUiThreadingHTTPServer(("127.0.0.1", 0), make_handler(application))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port
    warehouse_payload = {
        "warehouse": {
            "name": "Kho RBAC",
            "family": "tagStandard41h12",
            "rows": 1,
            "columns": 1,
            "start_tag_id": 0,
            "cells": [],
        }
    }
    try:
        status, _, guest = _request(port, "GET", "/api/v1/me")
        assert status == HTTPStatus.OK
        assert guest == {
            "authenticated": False,
            "role": "guest",
            "capabilities": GUEST_CAPABILITIES,
        }

        status, _, _ = _request(
            port,
            "POST",
            "/api/config",
            payload=warehouse_payload,
        )
        assert status == HTTPStatus.UNAUTHORIZED

        status, headers, operator_login = _request(
            port,
            "POST",
            "/api/auth/login",
            payload={"token": "operator-token"},
        )
        assert status == HTTPStatus.OK
        assert operator_login == {"ok": True, "role": "operator"}
        operator_set_cookies = _set_cookies(headers)
        assert len(operator_set_cookies) == 2
        primary_cookie_header = next(
            item
            for item in operator_set_cookies
            if item.startswith(f"{SESSION_COOKIE}=")
        )
        assert any(
            item.startswith(f"{CAMERA_ADMIN_COOKIE}=deleted;")
            and "Max-Age=0" in item
            for item in operator_set_cookies
        )
        operator_cookie = _cookie_pair(primary_cookie_header)

        status, _, operator = _request(
            port,
            "GET",
            "/api/v1/me",
            cookie=operator_cookie,
        )
        assert status == HTTPStatus.OK
        assert operator == {
            "authenticated": True,
            "role": "operator",
            "capabilities": OPERATOR_CAPABILITIES,
        }

        status, _, denied = _request(
            port,
            "POST",
            "/api/config",
            payload=warehouse_payload,
            cookie=operator_cookie,
        )
        assert status == HTTPStatus.FORBIDDEN
        assert denied["code"] == "camera_admin_required"
        assert not config_path.exists()

        # The legacy second step remains available to an authenticated operator.
        status, headers, elevated = _request(
            port,
            "POST",
            "/api/auth/camera/login",
            payload={"token": "admin-token"},
            cookie=operator_cookie,
        )
        assert status == HTTPStatus.OK
        assert elevated == {"ok": True, "role": "admin"}
        admin_step_cookie = _cookie_pair(_set_cookies(headers)[0])
        elevated_cookies = f"{operator_cookie}; {admin_step_cookie}"

        status, _, admin = _request(
            port,
            "GET",
            "/api/v1/me",
            cookie=elevated_cookies,
        )
        assert status == HTTPStatus.OK
        assert admin == {
            "authenticated": True,
            "role": "admin",
            "capabilities": ADMIN_CAPABILITIES,
        }

        status, headers, locked = _request(
            port,
            "POST",
            "/api/auth/admin/lock",
            payload={},
            cookie=elevated_cookies,
        )
        assert status == HTTPStatus.OK
        assert locked == {"ok": True, "role": "operator"}
        lock_headers = _set_cookies(headers)
        assert len(lock_headers) == 1
        assert lock_headers[0].startswith(f"{CAMERA_ADMIN_COOKIE}=deleted;")
        assert "Max-Age=0" in lock_headers[0]

        # The stale browser cookie no longer grants privilege, while the
        # original primary session remains usable.
        status, _, after_lock = _request(
            port,
            "GET",
            "/api/v1/me",
            cookie=elevated_cookies,
        )
        assert status == HTTPStatus.OK
        assert after_lock["role"] == "operator"

        # Administrator credentials can perform a single-step login and must
        # receive both session cookies in one response.
        status, headers, direct_admin_login = _request(
            port,
            "POST",
            "/api/auth/login",
            payload={"token": "admin-token"},
        )
        assert status == HTTPStatus.OK
        assert direct_admin_login == {"ok": True, "role": "admin"}
        direct_set_cookies = _set_cookies(headers)
        assert len(direct_set_cookies) == 2
        assert any(item.startswith(f"{SESSION_COOKIE}=") for item in direct_set_cookies)
        assert any(
            item.startswith(f"{CAMERA_ADMIN_COOKIE}=") for item in direct_set_cookies
        )
        direct_admin_cookies = "; ".join(
            _cookie_pair(item) for item in direct_set_cookies
        )

        status, _, rejected_media = _request(
            port,
            "POST",
            "/api/config",
            payload=warehouse_payload,
            cookie=direct_admin_cookies,
            content_type="text/plain",
        )
        assert status == HTTPStatus.UNSUPPORTED_MEDIA_TYPE
        assert rejected_media["error"] == "Content-Type must be application/json"
        assert not config_path.exists()

        status, _, rejected_origin = _request(
            port,
            "POST",
            "/api/config",
            payload=warehouse_payload,
            cookie=direct_admin_cookies,
            origin="https://attacker.example",
        )
        assert status == HTTPStatus.FORBIDDEN
        assert rejected_origin["code"] == "origin_not_allowed"
        assert not config_path.exists()

        status, _, saved = _request(
            port,
            "POST",
            "/api/config",
            payload=warehouse_payload,
            cookie=direct_admin_cookies,
        )
        assert status == HTTPStatus.OK
        assert saved["warehouse"]["name"] == "Kho RBAC"
        assert config_path.exists()

        # A deliberate operator sign-in must revoke and clear a previously
        # valid elevated cookie from the same browser.
        status, headers, operator_relogin = _request(
            port,
            "POST",
            "/api/auth/login",
            payload={"token": "operator-token"},
            cookie=direct_admin_cookies,
        )
        assert status == HTTPStatus.OK
        assert operator_relogin == {"ok": True, "role": "operator"}
        relogin_headers = _set_cookies(headers)
        relogin_primary = _cookie_pair(
            next(
                item
                for item in relogin_headers
                if item.startswith(f"{SESSION_COOKIE}=")
            )
        )
        assert any(
            item.startswith(f"{CAMERA_ADMIN_COOKIE}=deleted;")
            and "Max-Age=0" in item
            for item in relogin_headers
        )
        stale_admin_pair = next(
            _cookie_pair(item)
            for item in direct_set_cookies
            if item.startswith(f"{CAMERA_ADMIN_COOKIE}=")
        )
        downgraded_cookies = f"{relogin_primary}; {stale_admin_pair}"
        status, _, downgraded = _request(
            port,
            "GET",
            "/api/v1/me",
            cookie=downgraded_cookies,
        )
        assert status == HTTPStatus.OK
        assert downgraded["role"] == "operator"

        status, headers, logged_out = _request(
            port,
            "POST",
            "/api/auth/logout",
            payload={},
            cookie=downgraded_cookies,
        )
        assert status == HTTPStatus.OK
        assert logged_out == {"ok": True, "role": "guest"}
        logout_headers = _set_cookies(headers)
        assert len(logout_headers) == 2
        assert any(
            item.startswith(f"{SESSION_COOKIE}=deleted;") and "Max-Age=0" in item
            for item in logout_headers
        )
        assert any(
            item.startswith(f"{CAMERA_ADMIN_COOKIE}=deleted;")
            and "Max-Age=0" in item
            for item in logout_headers
        )

        status, _, after_logout = _request(
            port,
            "GET",
            "/api/v1/me",
            cookie=downgraded_cookies,
        )
        assert status == HTTPStatus.OK
        assert after_logout == guest
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        application.close()


def test_operator_status_projection_removes_admin_diagnostics() -> None:
    raw = {
        "version": "test",
        "cameras": [
            {
                "id": "camera-a",
                "label": "Camera A",
                "zone": "Kho",
                "enabled": True,
                "draw_detections": True,
                "state": "online",
                "fps": 15.0,
                "source_width": 1920,
                "source_height": 1080,
                "detector_backend": "native-cpp",
                "adaptive_reason": "host_budget",
                "detector_latency_ms": 12.5,
                "detections": [{"id": 5, "secret": "raw"}],
                "overlay": {
                    "frame_width": 1920,
                    "frame_height": 1080,
                    "detections": [
                        {
                            "id": 5,
                            "corners_px": [[1, 1], [2, 1], [2, 2], [1, 2]],
                            "edge_px": 20.0,
                            "hamming": 0,
                            "matched_bits": 36,
                            "expected_bits": "secret-reference",
                            "geometry": {
                                "status": "STABLE",
                                "current_corners": [[0.1, 0.1]],
                                "reference_corners": "secret-reference",
                            },
                        }
                    ],
                },
            }
        ],
        "warehouse": {
            "generated_at": "now",
            "rows": 1,
            "columns": 1,
            "matrix": [["EMPTY"]],
            "state_age_s": [[2.0]],
            "view_health": [[[
                {
                    "camera_id": "camera-a",
                    "label": "Camera A",
                    "status": "VISIBLE",
                    "reason": "tag_visible",
                }
            ]]],
            "summary": {"empty": 1},
            "internal_detail": "secret",
        },
    }

    projected = WebUiApplication.project_status(raw, include_diagnostics=False)

    camera = projected["cameras"][0]
    assert camera["id"] == "camera-a"
    assert "detector_backend" not in camera
    assert "adaptive_reason" not in camera
    assert "detector_latency_ms" not in camera
    assert "detections" not in camera
    detection = camera["overlay"]["detections"][0]
    assert set(detection) == {"id", "corners_px", "edge_px", "hamming", "geometry"}
    assert set(detection["geometry"]) == {"status", "current_corners"}
    assert set(projected["warehouse"]) == {
        "generated_at",
        "rows",
        "columns",
        "matrix",
        "state_age_s",
        "view_health",
        "summary",
    }
    assert WebUiApplication.project_status(raw, include_diagnostics=True) is raw


def test_application_never_promotes_a_shared_role_credential(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must be different"):
        WebUiApplication(
            tmp_path / "monitoring.toml",
            "shared-token",
            camera_admin_token="shared-token",
        )
