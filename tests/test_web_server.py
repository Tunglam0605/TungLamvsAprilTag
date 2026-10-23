"""Regression tests for the WebUI HTTP server lifecycle."""

from __future__ import annotations

import socket
from http.server import BaseHTTPRequestHandler

import pytest

from tunglam_apriltag.web.http import WebUiThreadingHTTPServer
from tunglam_apriltag.webui import webui_access_tokens


class _NoopHandler(BaseHTTPRequestHandler):
    """Handler is never invoked; the test only exercises server binding."""


def test_webui_server_bind_does_not_perform_reverse_dns(monkeypatch) -> None:
    def fail_getfqdn(_name: str = "") -> str:
        raise AssertionError("WebUI startup must not perform reverse DNS")

    monkeypatch.setattr(socket, "getfqdn", fail_getfqdn)

    server = WebUiThreadingHTTPServer(("0.0.0.0", 0), _NoopHandler)
    try:
        assert server.server_name == "0.0.0.0"
        assert server.server_port > 0
        assert server.server_address[1] == server.server_port
    finally:
        server.server_close()


def test_webui_requires_a_separate_admin_credential(monkeypatch) -> None:
    monkeypatch.setenv("APRILTAG_WEBUI_TOKEN", "operator-token")
    monkeypatch.delenv("APRILTAG_CAMERA_ADMIN_TOKEN", raising=False)

    with pytest.raises(ValueError, match="APRILTAG_CAMERA_ADMIN_TOKEN must not be empty"):
        webui_access_tokens()

    monkeypatch.setenv("APRILTAG_CAMERA_ADMIN_TOKEN", "operator-token")
    with pytest.raises(ValueError, match="must be different"):
        webui_access_tokens()

    monkeypatch.setenv("APRILTAG_CAMERA_ADMIN_TOKEN", "admin-token")
    assert webui_access_tokens() == ("operator-token", "admin-token")
