"""Session and login-rate-limit policy for the local WebUI."""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Callable

SESSION_COOKIE = "apriltag_webui_session"
CAMERA_ADMIN_COOKIE = "apriltag_camera_admin_session"
LOGIN_ATTEMPT_WINDOW_SECONDS = 300
LOGIN_ATTEMPT_LIMIT = 5
LOGGER = logging.getLogger(__name__)


class SessionStore:
    """Thread-safe, in-memory WebUI sessions with per-client login limiting."""

    def __init__(
        self,
        token: str | tuple[str, ...],
        session_seconds: int,
        *,
        cookie_name: str = SESSION_COOKIE,
        clock: Callable[[], float] = time.time,
        sliding: bool = True,
        storage_path: Path | str | None = None,
    ) -> None:
        """Configure an isolated session namespace and its sliding lifetime."""
        tokens = (token,) if isinstance(token, str) else tuple(token)
        tokens = tuple(dict.fromkeys(tokens))
        if not tokens or any(not item for item in tokens):
            raise ValueError("APRILTAG_WEBUI_TOKEN must not be empty")
        if session_seconds < 60:
            raise ValueError("session_seconds must be at least 60")
        if not cookie_name or any(character in cookie_name for character in "=; "):
            raise ValueError("cookie_name is invalid")
        self._tokens = tokens
        self._session_seconds = session_seconds
        self._cookie_name = cookie_name
        self._clock = clock
        self._sliding = sliding
        self._storage_path = Path(storage_path).resolve() if storage_path else None
        self._persist_interval = min(60.0, max(15.0, session_seconds / 4))
        self._last_persisted_at = 0.0
        self._sessions: dict[str, float] = self._load_sessions()
        self._failed_logins: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def matches(self, token: object) -> bool:
        """Check a credential without issuing a session or changing rate limits."""
        if not isinstance(token, str):
            return False
        matched = False
        for accepted_token in self._tokens:
            matched = hmac.compare_digest(token, accepted_token) or matched
        return matched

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
            if self._sliding:
                self._sessions[session_id] = now + self._session_seconds
                if now - self._last_persisted_at >= self._persist_interval:
                    self._persist_locked(now)
            return True

    def login(self, token: object, client_ip: str) -> str | None:
        """Authenticate safely and issue a random session subject to rate limits."""
        if not isinstance(token, str):
            return None
        now = self._clock()
        with self._lock:
            # Login is the natural bounded cleanup point for abandoned browser
            # sessions; expired IDs must not accumulate until process restart.
            self._sessions = {
                session_id: expires_at
                for session_id, expires_at in self._sessions.items()
                if expires_at > now
            }
            attempts = [
                stamp
                for stamp in self._failed_logins.get(client_ip, [])
                if now - stamp < LOGIN_ATTEMPT_WINDOW_SECONDS
            ]
            if len(attempts) >= LOGIN_ATTEMPT_LIMIT:
                self._failed_logins[client_ip] = attempts
                raise PermissionError("Too many failed login attempts. Try again in 5 minutes.")
            if not self.matches(token):
                attempts.append(now)
                self._failed_logins[client_ip] = attempts
                return None
            # Keep recent failures until the fixed window expires. Clearing
            # them after a successful operator sign-in would let somebody who
            # knows the operator code repeatedly reset the limiter while
            # brute-forcing the administrator code through the unified form.
            if attempts:
                self._failed_logins[client_ip] = attempts
            else:
                self._failed_logins.pop(client_ip, None)
            session_id = secrets.token_urlsafe(32)
            self._sessions[session_id] = now + self._session_seconds
            self._persist_locked(now)
            return session_id

    def logout(self, cookie_header: str | None) -> None:
        """Invalidate the session referenced by a Cookie header."""
        session_id = self.cookie_value(cookie_header)
        if session_id:
            with self._lock:
                self._sessions.pop(session_id, None)
                self._persist_locked(self._clock())

    def revoke(self, session_id: str) -> None:
        """Invalidate one known session ID without reconstructing a Cookie header."""
        with self._lock:
            self._sessions.pop(session_id, None)
            self._persist_locked(self._clock())

    def _load_sessions(self) -> dict[str, float]:
        """Restore unexpired operational sessions after a process restart."""
        if self._storage_path is None or not self._storage_path.is_file():
            return {}
        now = self._clock()
        try:
            payload = json.loads(self._storage_path.read_text(encoding="utf-8"))
            sessions = payload.get("sessions", {}) if isinstance(payload, dict) else {}
            restored = {
                str(session_id): float(expires_at)
                for session_id, expires_at in sessions.items()
                if isinstance(session_id, str) and float(expires_at) > now
            }
            self._last_persisted_at = now
            return restored
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            LOGGER.warning("Ignoring invalid WebUI session store %s: %s", self._storage_path, exc)
            return {}

    def _persist_locked(self, now: float) -> None:
        """Atomically persist primary sessions; caller must hold ``_lock``."""
        if self._storage_path is None:
            return
        self._sessions = {
            session_id: expires_at
            for session_id, expires_at in self._sessions.items()
            if expires_at > now
        }
        temporary = self._storage_path.with_suffix(f"{self._storage_path.suffix}.tmp")
        try:
            self._storage_path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(
                json.dumps({"version": 1, "sessions": self._sessions}, separators=(",", ":")),
                encoding="utf-8",
            )
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            os.replace(temporary, self._storage_path)
            self._last_persisted_at = now
        except OSError as exc:
            LOGGER.warning("Could not persist WebUI sessions to %s: %s", self._storage_path, exc)
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def cookie_header(self, session_id: str, *, clear: bool = False) -> str:
        """Build a hardened Set-Cookie value for creating or clearing a session."""
        headers = [
            f"{self._cookie_name}={session_id}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
        ]
        # Normal cookies intentionally have no browser-side fixed Max-Age. The
        # server enforces the sliding idle timeout; a fixed browser deadline
        # would otherwise log out an actively monitored dashboard after 30
        # minutes even while SSE/status traffic keeps the session alive.
        if clear:
            headers.append("Max-Age=0")
        return "; ".join(headers)

