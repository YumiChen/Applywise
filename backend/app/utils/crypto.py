"""Field-level encryption for sensitive personal data (Fernet, with key rotation)."""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.config import get_settings


class EncryptionNotConfiguredError(RuntimeError):
    pass


class DecryptionError(EncryptionNotConfiguredError):
    """A stored value was encrypted with a key that is no longer configured."""


@lru_cache
def _fernet() -> MultiFernet:
    keys = get_settings().data_encryption_keys
    if keys is None or not keys.get_secret_value().strip():
        raise EncryptionNotConfiguredError("DATA_ENCRYPTION_KEYS is not set")
    try:
        return MultiFernet(
            [Fernet(k.strip().encode()) for k in keys.get_secret_value().split(",") if k.strip()]
        )
    except ValueError as exc:
        raise EncryptionNotConfiguredError("DATA_ENCRYPTION_KEYS contains an invalid key") from exc


def encrypt_str(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_str(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError("Unable to decrypt with the configured keys") from exc
