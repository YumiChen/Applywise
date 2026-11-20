"""Reusable answers to common application questions (encrypted at rest)."""

import re
import uuid
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.logging import get_logger
from app.models import ApplicationAnswer
from app.models.application_answer import AnswerState, Sensitivity, SharePolicy
from app.schemas.application_answer import AnswerIn, AnswerOut
from app.services.answer_catalog import CATALOG, CATALOG_BY_KEY, CUSTOM_PREFIX
from app.utils.crypto import DecryptionError, decrypt_str, encrypt_str

log = get_logger(__name__)

_CUSTOM_KEY = re.compile(r"^custom:[a-z0-9-]{1,60}$")


class AnswerValidationError(ValueError):
    pass


def _validate_value(question_type: str, options: list[str], value: str, label: str) -> str:
    value = value.strip()
    if question_type in ("select", "yes_no") and value not in options:
        raise AnswerValidationError(f"'{label}': choose one of the listed options.")
    if question_type == "date":
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise AnswerValidationError(f"'{label}': use a valid date (YYYY-MM-DD).") from exc
    if question_type == "url" and not value.lower().startswith(("http://", "https://")):
        raise AnswerValidationError(f"'{label}': enter a URL starting with http:// or https://.")
    return value


class AnswerService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_for_user(self, user_id: uuid.UUID) -> list[AnswerOut]:
        rows = {
            r.question_key: r
            for r in (
                await self.db.execute(
                    select(ApplicationAnswer).where(ApplicationAnswer.user_id == user_id)
                )
            ).scalars()
        }
        out: list[AnswerOut] = []
        for q in CATALOG:
            out.append(
                self._to_out(
                    q.key,
                    q.question,
                    q.type,
                    q.options,
                    q.help_text,
                    q.group,
                    q.sensitivity,
                    False,
                    rows.get(q.key),
                )
            )
        for key, row in sorted(rows.items(), key=lambda kv: kv[1].created_at):
            if key.startswith(CUSTOM_PREFIX):
                out.append(
                    self._to_out(
                        key,
                        row.question,
                        "textarea",
                        [],
                        None,
                        "Custom answers",
                        row.sensitivity_level,
                        True,
                        row,
                    )
                )
        return out

    @staticmethod
    def _to_out(key, question, qtype, options, help_text, group, sensitivity, is_custom, row):  # type: ignore[no-untyped-def]
        state = "unanswered"
        answer = None
        unreadable = False
        if row is not None:
            state = row.answer_state
            if row.answer_encrypted:
                try:
                    answer = decrypt_str(row.answer_encrypted)
                except DecryptionError:
                    # Encrypted under a key that's no longer configured (e.g. DATA_ENCRYPTION_KEYS
                    # was replaced instead of rotated). Don't fail the whole list: report it so
                    # the user can re-enter it. Saving a new value overwrites it.
                    log.warning("answer_undecryptable", answer_id=str(row.id), question_key=key)
                    unreadable = True
                    state = "unanswered"
        return AnswerOut(
            question_key=key,
            question=question,
            type=qtype,
            options=options,
            help_text=help_text,
            group=group,
            sensitivity=sensitivity,
            is_custom=is_custom,
            answer=answer,
            answer_state=state,
            unreadable=unreadable,
            share_policy=(
                (row.share_policy if row else SharePolicy.ASK_EACH_TIME)
                if sensitivity == Sensitivity.PROTECTED
                else None
            ),
            updated_at=row.updated_at if row else None,
        )

    async def save(self, user_id: uuid.UUID, answers: list[AnswerIn]) -> list[AnswerOut]:
        existing = {
            r.question_key: r
            for r in (
                await self.db.execute(
                    select(ApplicationAnswer).where(ApplicationAnswer.user_id == user_id)
                )
            ).scalars()
        }
        for item in answers:
            catalog = CATALOG_BY_KEY.get(item.question_key)
            if catalog is None:
                if not _CUSTOM_KEY.match(item.question_key):
                    raise AnswerValidationError(f"Unknown question '{item.question_key}'.")
                question = (item.question or "").strip()
                if not question:
                    raise AnswerValidationError("Custom answers need a question.")
                qtype, options, sensitivity = "textarea", [], Sensitivity.STANDARD
            else:
                question, qtype, options = catalog.question, catalog.type, catalog.options
                sensitivity = Sensitivity(catalog.sensitivity)

            row = existing.get(item.question_key)
            value = (item.answer or "").strip()
            if not item.prefer_not_to_answer and not value:
                # Cleared: forget the answer entirely.
                if row is not None:
                    await self.db.delete(row)
                    existing.pop(item.question_key)
                continue

            if row is None:
                row = ApplicationAnswer(user_id=user_id, question_key=item.question_key)
                self.db.add(row)
                existing[item.question_key] = row
            row.question = question
            row.sensitivity_level = sensitivity
            if item.prefer_not_to_answer:
                row.answer_state = AnswerState.PREFER_NOT_TO_ANSWER
                row.answer_encrypted = None
            else:
                row.answer_state = AnswerState.ANSWERED
                row.answer_encrypted = encrypt_str(_validate_value(qtype, options, value, question))
            if sensitivity == Sensitivity.PROTECTED:
                row.share_policy = (
                    item.share_policy or row.share_policy or SharePolicy.ASK_EACH_TIME
                )
            else:
                row.share_policy = None
        await self.db.commit()
        return await self.list_for_user(user_id)

    async def delete(self, user_id: uuid.UUID, question_key: str) -> bool:
        result = await self.db.execute(
            delete(ApplicationAnswer)
            .where(
                ApplicationAnswer.user_id == user_id, ApplicationAnswer.question_key == question_key
            )
            .returning(ApplicationAnswer.id)
        )
        await self.db.commit()
        return result.scalar_one_or_none() is not None
