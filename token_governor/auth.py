"""
API key authentication for the dashboard and SSE endpoints.
Timing-safe comparison to prevent oracle attacks.

Also provides username/password session management (for the React login UI).
Sessions are stored in memory (in-process); they expire after 24 h.
"""
from __future__ import annotations

import hmac
import secrets
import time
import threading
from typing import Optional, Dict

from token_governor.exceptions import AuthenticationError
from token_governor.logging_config import get_logger

logger = get_logger("token_governor.auth")

# ── Session store ─────────────────────────────────────────────────────────────

_SESSION_TTL = 60 * 60 * 24   # 24 hours
_sessions: Dict[str, dict] = {}   # token → {username, created_at}
_sessions_lock = threading.Lock()


def _prune_sessions() -> None:
    now = time.time()
    with _sessions_lock:
        expired = [t for t, s in _sessions.items() if now - s["created_at"] > _SESSION_TTL]
        for t in expired:
            del _sessions[t]


def create_session(username: str) -> str:
    """Generate a session token for a successfully authenticated user."""
    _prune_sessions()
    token = secrets.token_urlsafe(32)
    with _sessions_lock:
        _sessions[token] = {"username": username, "created_at": time.time()}
    return token


def validate_session(token: Optional[str]) -> Optional[str]:
    """Return username if token is valid, else None."""
    if not token:
        return None
    _prune_sessions()
    with _sessions_lock:
        sess = _sessions.get(token)
    if not sess:
        return None
    if time.time() - sess["created_at"] > _SESSION_TTL:
        return None
    return sess["username"]


def revoke_session(token: Optional[str]) -> None:
    if not token:
        return
    with _sessions_lock:
        _sessions.pop(token, None)


def verify_credentials(username: str, password: str,
                        expected_username: str, expected_password: str) -> bool:
    """Timing-safe username + password check."""
    u_ok = hmac.compare_digest(username.encode(), expected_username.encode())
    p_ok = hmac.compare_digest(password.encode(), expected_password.encode())
    return u_ok and p_ok


def extract_session_token(headers: dict, query: str = "") -> Optional[str]:
    """Extract session token from Cookie or ?session= query param."""
    # Cookie: tg_session=<token>
    lowered = {k.lower(): v for k, v in headers.items()}
    cookie = lowered.get("cookie", "")
    for part in cookie.split(";"):
        k, _, v = part.strip().partition("=")
        if k == "tg_session":
            return v.strip()
    # Fallback: query string ?session=<token>
    for part in query.split("&"):
        k, _, v = part.partition("=")
        if k.strip() == "session":
            return v.strip() or None
    return None

_HEADER_NAME = "X-TG-API-Key"
_QUERY_PARAM = "api_key"


def verify_api_key(
    provided: Optional[str],
    expected: Optional[str],
    *,
    auth_enabled: bool = True,
) -> None:
    """
    Raise AuthenticationError if auth is enabled and keys don't match.
    Uses hmac.compare_digest for timing-safe comparison.
    """
    if not auth_enabled:
        return

    if expected is None:
        # No key configured — allow all (dev mode)
        logger.debug("auth_skipped_no_key_configured")
        return

    if provided is None:
        logger.warning("auth_failed_no_key_provided")
        raise AuthenticationError("Missing API key (header X-TG-API-Key or ?api_key=...)")

    # Both must be non-empty strings for compare_digest
    if not hmac.compare_digest(provided.encode(), expected.encode()):
        logger.warning("auth_failed_invalid_key")
        raise AuthenticationError("Invalid API key")


def extract_api_key_from_headers(headers: dict[str, str]) -> Optional[str]:
    """Extract API key from HTTP headers (case-insensitive lookup)."""
    lowered = {k.lower(): v for k, v in headers.items()}
    return lowered.get(_HEADER_NAME.lower())


def extract_api_key_from_query(query_string: str) -> Optional[str]:
    """Extract api_key= from a raw query string."""
    for part in query_string.split("&"):
        if "=" in part:
            k, _, v = part.partition("=")
            if k.strip() == _QUERY_PARAM:
                return v.strip()
    return None
