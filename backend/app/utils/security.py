"""Token generation and keyed hashing.

Tokens are 256-bit random values. We persist only HMAC-SHA256(APP_SECRET, purpose:token) so a
database leak does not yield usable login links or sessions, and hashes for different purposes
can never be confused for one another.
"""

import hashlib
import hmac
import secrets

from app.config import get_settings


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def keyed_hash(purpose: str, value: str) -> str:
    key = get_settings().app_secret.get_secret_value().encode()
    return hmac.new(key, f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def hash_magic_token(token: str) -> str:
    return keyed_hash("magic-link", token)


def hash_session_token(token: str) -> str:
    return keyed_hash("session", token)


def csrf_token_for_session(session_token: str) -> str:
    """CSRF token bound to the session (signed double-submit pattern)."""
    return keyed_hash("csrf", session_token)


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def normalize_email(email: str) -> str:
    return email.strip().lower()
