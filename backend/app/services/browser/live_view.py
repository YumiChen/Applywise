"""Live View URLs: credentials for the remote browser, kept only in Redis, encrypted, with a TTL.

Anyone holding a Live View URL can watch and control the browser, so it is never written to the
database, job events or logs; the backend hands it to the session's owner on request only.
"""

import uuid
from datetime import datetime

from redis.asyncio import Redis

from app.utils.crypto import DecryptionError, decrypt_str, encrypt_str


def _key(session_id: uuid.UUID) -> str:
    return f"browser:live:{session_id}"


async def store(redis: Redis, session_id: uuid.UUID, url: str, ttl_s: int) -> None:
    await redis.set(_key(session_id), encrypt_str(url), ex=max(ttl_s, 60))


async def extend(redis: Redis, session_id: uuid.UUID, until: datetime, now: datetime) -> None:
    await redis.expire(_key(session_id), max(int((until - now).total_seconds()) + 60, 60))


async def get(redis: Redis, session_id: uuid.UUID) -> str | None:
    token = await redis.get(_key(session_id))
    if not token:
        return None
    try:
        return decrypt_str(token)
    except DecryptionError:
        return None


async def exists(redis: Redis, session_id: uuid.UUID) -> bool:
    return bool(await redis.exists(_key(session_id)))


async def forget(redis: Redis, session_id: uuid.UUID) -> None:
    await redis.delete(_key(session_id))


def is_safe_url(url: object) -> bool:
    return isinstance(url, str) and url.startswith("https://") and len(url) <= 2048
