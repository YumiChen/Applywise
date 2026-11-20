"""Passwordless authentication: magic-link issuance/verification and server-side sessions."""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.logging import get_logger
from app.models import AuditEvent, MagicLinkToken, User, UserSession
from app.models.mixins import utcnow
from app.utils.security import (
    generate_token,
    hash_magic_token,
    hash_session_token,
    normalize_email,
)

log = get_logger(__name__)

# Throttle last_seen_at writes so authenticated reads don't write on every request.
_LAST_SEEN_WRITE_INTERVAL = timedelta(minutes=5)


class InvalidMagicLink(Exception):
    """Token unknown, expired, already used, or account disabled. Deliberately non-specific."""


@dataclass(frozen=True)
class IssuedMagicLink:
    token: str
    link: str


@dataclass(frozen=True)
class CreatedSession:
    session: UserSession
    token: str
    user: User


class AuthService:
    def __init__(self, db: AsyncSession, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    # --- Magic links -----------------------------------------------------------------------

    async def issue_magic_link(self, email: str, ip: str | None) -> IssuedMagicLink | None:
        """Create a single-use login token for ``email``.

        Returns ``None`` (without revealing why) when the address is not permitted on this
        instance. Callers must respond identically in both cases to prevent enumeration.
        """
        email = normalize_email(email)
        if not self.settings.email_is_allowed(email):
            # Burn comparable CPU so timing doesn't reveal the allowlist decision.
            hash_magic_token(generate_token())
            return None

        token = generate_token()
        self.db.add(
            MagicLinkToken(
                token_hash=hash_magic_token(token),
                email=email,
                expires_at=utcnow() + timedelta(minutes=self.settings.magic_link_ttl_minutes),
                requested_ip=ip,
            )
        )
        await self.db.commit()
        base = self.settings.public_app_url.rstrip("/")
        return IssuedMagicLink(token=token, link=f"{base}/auth/verify#token={token}")

    async def consume_magic_link(
        self, token: str, ip: str | None, user_agent: str | None
    ) -> CreatedSession:
        """Atomically consume a token, provision the user if needed, and open a session."""
        now = utcnow()
        consumed = await self.db.execute(
            update(MagicLinkToken)
            .where(
                MagicLinkToken.token_hash == hash_magic_token(token),
                MagicLinkToken.consumed_at.is_(None),
                MagicLinkToken.expires_at > now,
            )
            .values(consumed_at=now)
            .returning(MagicLinkToken.email)
        )
        email = consumed.scalar_one_or_none()
        if email is None:
            await self.db.rollback()
            raise InvalidMagicLink

        # Re-check the allowlist at use time in case configuration tightened since issuance.
        if not self.settings.email_is_allowed(email):
            await self.db.rollback()
            raise InvalidMagicLink

        # Any other outstanding links for this address are now pointless; retire them.
        await self.db.execute(
            update(MagicLinkToken)
            .where(MagicLinkToken.email == email, MagicLinkToken.consumed_at.is_(None))
            .values(consumed_at=now)
        )

        user = await self._get_or_create_user(email)
        if not user.is_active:
            await self.db.rollback()
            raise InvalidMagicLink

        created = self._new_session(user, ip, user_agent)
        self.db.add(AuditEvent(user_id=user.id, action="auth.login", ip_address=ip, details={}))
        await self.db.commit()
        log.info("login_succeeded", user_id=str(user.id))
        return created

    async def _get_or_create_user(self, email: str) -> User:
        await self.db.execute(
            insert(User)
            .values(id=uuid.uuid4(), email=email, is_active=True)
            .on_conflict_do_nothing(index_elements=[User.email])
        )
        return (await self.db.execute(select(User).where(User.email == email))).scalar_one()

    # --- Sessions --------------------------------------------------------------------------

    def _new_session(self, user: User, ip: str | None, user_agent: str | None) -> CreatedSession:
        token = generate_token()
        now = utcnow()
        session = UserSession(
            user_id=user.id,
            token_hash=hash_session_token(token),
            last_seen_at=now,
            expires_at=now + timedelta(hours=self.settings.session_absolute_ttl_hours),
            ip_address=ip,
            user_agent=(user_agent or "")[:512] or None,
        )
        self.db.add(session)
        return CreatedSession(session=session, token=token, user=user)

    async def resolve_session(self, token: str) -> tuple[UserSession, User] | None:
        """Return the live session and its active user, or ``None``."""
        now = utcnow()
        row = (
            await self.db.execute(
                select(UserSession, User)
                .join(User, User.id == UserSession.user_id)
                .where(
                    UserSession.token_hash == hash_session_token(token),
                    UserSession.revoked_at.is_(None),
                    UserSession.expires_at > now,
                    User.is_active.is_(True),
                )
            )
        ).one_or_none()
        if row is None:
            return None
        session, user = row
        if session.last_seen_at + timedelta(hours=self.settings.session_idle_ttl_hours) <= now:
            return None
        if now - session.last_seen_at > _LAST_SEEN_WRITE_INTERVAL:
            session.last_seen_at = now
            await self.db.commit()
        return session, user

    async def list_sessions(self, user_id: uuid.UUID) -> list[UserSession]:
        now = utcnow()
        idle_cutoff = now - timedelta(hours=self.settings.session_idle_ttl_hours)
        result = await self.db.execute(
            select(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
                UserSession.last_seen_at > idle_cutoff,
            )
            .order_by(UserSession.last_seen_at.desc())
        )
        return list(result.scalars())

    async def revoke_session(
        self, user_id: uuid.UUID, session_id: uuid.UUID, ip: str | None
    ) -> bool:
        """Revoke one of *this user's* sessions. Returns False if not found (or not theirs)."""
        result = await self.db.execute(
            update(UserSession)
            .where(
                UserSession.id == session_id,
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=utcnow())
            .returning(UserSession.id)
        )
        revoked = result.scalar_one_or_none() is not None
        if revoked:
            self.db.add(
                AuditEvent(
                    user_id=user_id,
                    action="auth.session_revoked",
                    ip_address=ip,
                    details={"session_id": str(session_id)},
                )
            )
        await self.db.commit()
        return revoked

    async def revoke_other_sessions(
        self, user_id: uuid.UUID, keep_session_id: uuid.UUID, ip: str | None
    ) -> int:
        result = await self.db.execute(
            update(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.id != keep_session_id,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=utcnow())
        )
        count = result.rowcount or 0
        self.db.add(
            AuditEvent(
                user_id=user_id,
                action="auth.other_sessions_revoked",
                ip_address=ip,
                details={"count": count},
            )
        )
        await self.db.commit()
        return count

    async def logout(self, session: UserSession, ip: str | None) -> None:
        await self.db.execute(
            update(UserSession).where(UserSession.id == session.id).values(revoked_at=utcnow())
        )
        self.db.add(
            AuditEvent(user_id=session.user_id, action="auth.logout", ip_address=ip, details={})
        )
        await self.db.commit()
