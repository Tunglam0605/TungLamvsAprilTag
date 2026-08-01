"""Unit tests for isolated WebUI session policy."""

from __future__ import annotations

import pytest

from tunglam_apriltag.web.security import (
    CAMERA_ADMIN_COOKIE,
    LOGIN_ATTEMPT_LIMIT,
    SESSION_COOKIE,
    SessionStore,
)


def test_session_is_renewed_and_expires() -> None:
    now = [100.0]
    store = SessionStore("a-safe-token", 60, clock=lambda: now[0])

    session_id = store.login("a-safe-token", "127.0.0.1")
    assert session_id is not None
    cookie = f"other=value; {SESSION_COOKIE}={session_id}"
    assert store.authorized(cookie)

    now[0] = 159.0
    assert store.authorized(cookie)
    now[0] = 220.0
    assert not store.authorized(cookie)


def test_failed_logins_are_rate_limited_per_client() -> None:
    store = SessionStore("a-safe-token", 60, clock=lambda: 100.0)

    for _ in range(LOGIN_ATTEMPT_LIMIT):
        assert store.login("incorrect", "127.0.0.1") is None
    with pytest.raises(PermissionError, match="Too many failed"):
        store.login("incorrect", "127.0.0.1")


def test_logout_clears_the_session_and_cookie_is_http_only() -> None:
    store = SessionStore("a-safe-token", 60)
    session_id = store.login("a-safe-token", "127.0.0.1")
    assert session_id is not None
    cookie = f"{SESSION_COOKIE}={session_id}"

    assert "HttpOnly" in store.cookie_header(session_id)
    store.logout(cookie)
    assert not store.authorized(cookie)


def test_session_store_supports_an_isolated_camera_admin_cookie() -> None:
    store = SessionStore(
        "camera-admin-token",
        60,
        cookie_name=CAMERA_ADMIN_COOKIE,
    )
    session_id = store.login("camera-admin-token", "127.0.0.1")
    assert session_id is not None

    webui_cookie = f"{SESSION_COOKIE}=unrelated"
    admin_cookie = f"{CAMERA_ADMIN_COOKIE}={session_id}"
    assert not store.authorized(webui_cookie)
    assert store.authorized(admin_cookie)
    assert store.cookie_header(session_id).startswith(
        f"{CAMERA_ADMIN_COOKIE}={session_id};",
    )
