import pytest
from pydantic import ValidationError

from app.config import Settings
from app.logging import _redact
from app.utils.security import csrf_token_for_session, hash_magic_token, hash_session_token


def test_hashes_are_purpose_separated() -> None:
    assert hash_magic_token("abc") != hash_session_token("abc") != csrf_token_for_session("abc")


def test_redaction_masks_sensitive_keys() -> None:
    out = _redact({"token": "t", "nested": {"api_key": "k", "ok": 1}, "Cookie": "c", "count": 3})
    assert out == {
        "token": "[REDACTED]",
        "nested": {"api_key": "[REDACTED]", "ok": 1},
        "Cookie": "[REDACTED]",
        "count": 3,
    }


def test_production_rejects_weak_config() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production", app_secret="short", email_backend="smtp")
    with pytest.raises(ValidationError):
        Settings(app_env="production", app_secret="x" * 40, email_backend="console")
    with pytest.raises(ValidationError):  # missing DATA_ENCRYPTION_KEYS
        Settings(
            app_env="production",
            app_secret="x" * 40,
            email_backend="smtp",
            data_encryption_keys=None,
        )
    Settings(
        app_env="production",
        app_secret="x" * 40,
        email_backend="smtp",
        cookie_secure=True,
        data_encryption_keys="k",
    )


def test_allowlist_parsing() -> None:
    s = Settings(
        app_secret="x",
        allowed_email_domains="Corp.Example, other.example",
        allowed_emails="boss@gmail.example",
    )
    assert s.email_is_allowed("a@corp.example")
    assert s.email_is_allowed("BOSS@gmail.example")
    assert not s.email_is_allowed("a@gmail.example")
    assert Settings(app_secret="x").email_is_allowed("anyone@anywhere.example")
