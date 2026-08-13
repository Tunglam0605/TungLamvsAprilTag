"""Regression tests for the WebUI HTTP server lifecycle."""

from __future__ import annotations

import socket
from http.server import BaseHTTPRequestHandler

from tunglam_apriltag.web.http import WebUiThreadingHTTPServer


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
