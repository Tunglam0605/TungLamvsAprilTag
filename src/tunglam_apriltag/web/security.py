"""Session and login-rate-limit policy for the local WebUI."""

from __future__ import annotations

import hmac
import secrets
import threading
import time
from typing import Callable

SESSION_COOKIE = "apriltag_webui_session"
CAMERA_ADMIN_COOKIE = "apriltag_camera_admin_session"
LOGIN_ATTEMPT_WINDOW_SECONDS = 300
LOGIN_ATTEMPT_LIMIT = 5


class SessionStore:
    """Thread-safe, in-memory WebUI sessions with per-client login limiting."""

    def __init__(
        self,
        token: str,
        session_seconds: int,
        *,
        cookie_name: str = SESSION_COOKIE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Configure an isolated session namespace and its sliding lifetime."""
        if not token:
            raise ValueError("APRILTAG_WEBUI_TOKEN must not be empty")
        if session_seconds < 60:
            raise ValueError("session_seconds must be at least 60")
        if not cookie_name or any(character in cookie_name for character in "=; "):
            raise ValueError("cookie_name is invalid")
        self._token = token
        self._session_seconds = session_seconds
        self._cookie_name = cookie_name
        self._clock = clock
        self._sessions: dict[str, float] = {}
        self._failed_logins: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def cookie_value(self, cookie_header: str | None) -> str | None:
        """Extract this store's session ID from an HTTP Cookie header."""
        if not cookie_header:
            return None
        for item in cookie_header.split(";"):
            key, separator, value = item.strip().partition("=")
            if separator and key == self._cookie_name:
                return value
        return None

    def authorized(self, cookie_header: str | None) -> bool:
        """Validate a session and extend its sliding expiration when active."""
        session_id = self.cookie_value(cookie_header)
        if not session_id:
            return False
        now = self._clock()
        with self._lock:
            expires_at = self._sessions.get(session_id)
            if expires_at is None or expires_at <= now:
                self._sessions.pop(session_id, None)
                return False
            self._sessions[session_id] = now + self._session_seconds
            return True

    def login(self, token: object, client_ip: str) -> str | None:
        """Authenticate safely and issue a random session subject to rate limits."""
        if not isinstance(token, str):
            return None
        now = self._clock()
        with self._lock:
            attempts = [
                stamp
                for stamp in self._failed_logins.get(client_ip, [])
                if now - stamp < LOGIN_ATTEMPT_WINDOW_SECONDS
            ]
            if len(attempts) >= LOGIN_ATTEMPT_LIMIT:
                self._failed_logins[client_ip] = attempts
                raise PermissionError("Too many failed login attempts. Try again in 5 minutes.")
            if not hmac.compare_digest(token, self._token):
                attempts.append(now)
                self._failed_logins[client_ip] = attempts
                return None
            self._failed_logins.pop(client_ip, None)
            session_id = secrets.token_urlsafe(32)
            self._sessions[session_id] = now + self._session_seconds
            return session_id

    def logout(self, cookie_header: str | None) -> None:
        """Invalidate the session referenced by a Cookie header."""
        session_id = self.cookie_value(cookie_header)
        if session_id:
            with self._lock:
                self._sessions.pop(session_id, None)

    def cookie_header(self, session_id: str, *, clear: bool = False) -> str:
        """Build a hardened Set-Cookie value for creating or clearing a session."""
        headers = [
            f"{self._cookie_name}={session_id}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
        ]
        headers.append("Max-Age=0" if clear else f"Max-Age={self._session_seconds}")
        return "; ".join(headers)
