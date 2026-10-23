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


def test_primary_session_survives_process_restart(tmp_path) -> None:
    now = [1000.0]
    storage = tmp_path / "operator-sessions.json"
    first = SessionStore(
        "a-safe-token",
        120,
        clock=lambda: now[0],
        storage_path=storage,
    )
    session_id = first.login("a-safe-token", "127.0.0.1")
    assert session_id is not None
    cookie = f"{SESSION_COOKIE}={session_id}"
    assert storage.is_file()

    now[0] = 1010.0
    restarted = SessionStore(
        "a-safe-token",
        120,
        clock=lambda: now[0],
        storage_path=storage,
    )
    assert restarted.authorized(cookie)

    restarted.logout(cookie)
    after_logout = SessionStore(
        "a-safe-token",
        120,
        clock=lambda: now[0],
        storage_path=storage,
    )
    assert not after_logout.authorized(cookie)


def test_non_sliding_admin_session_has_an_absolute_expiry() -> None:
    now = [100.0]
    store = SessionStore(
        "admin-token",
        60,
        cookie_name=CAMERA_ADMIN_COOKIE,
        clock=lambda: now[0],
        sliding=False,
    )

    session_id = store.login("admin-token", "127.0.0.1")
    assert session_id is not None
    cookie = f"{CAMERA_ADMIN_COOKIE}={session_id}"
    now[0] = 150.0
    assert store.authorized(cookie)
    now[0] = 161.0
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

    issued_cookie = store.cookie_header(session_id)
    assert "HttpOnly" in issued_cookie
    assert "Max-Age" not in issued_cookie
    assert "Max-Age=0" in store.cookie_header("deleted", clear=True)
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


def test_primary_session_store_accepts_operator_and_admin_credentials() -> None:
    store = SessionStore(("operator-token", "admin-token"), 60)

    assert store.matches("operator-token")
    assert store.matches("admin-token")
    assert not store.matches("incorrect")
    assert store.login("operator-token", "127.0.0.1") is not None
    admin_session = store.login("admin-token", "127.0.0.1")
    assert admin_session is not None

    store.revoke(admin_session)
    assert not store.authorized(f"{SESSION_COOKIE}={admin_session}")


def test_valid_operator_login_cannot_reset_unified_admin_rate_limit() -> None:
    now = [100.0]
    store = SessionStore(
        ("operator-token", "admin-token"),
        60,
        clock=lambda: now[0],
    )

    for _ in range(LOGIN_ATTEMPT_LIMIT - 1):
        assert store.login("incorrect-admin-guess", "127.0.0.1") is None

    # A known lower-privilege credential may still sign in, but it must not
    # erase the administrator guesses accumulated for this client.
    assert store.login("operator-token", "127.0.0.1") is not None
    assert store.login("one-more-wrong-guess", "127.0.0.1") is None
    with pytest.raises(PermissionError, match="Too many failed"):
        store.login("admin-token", "127.0.0.1")

    now[0] += 301.0
    assert store.login("admin-token", "127.0.0.1") is not None
