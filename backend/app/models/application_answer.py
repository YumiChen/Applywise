import uuid
from enum import StrEnum

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey


class Sensitivity(StrEnum):
    STANDARD = "standard"
    SENSITIVE = "sensitive"  # eligibility, legal declarations
    PROTECTED = "protected"  # voluntary self-identification (never used for matching)


class AnswerState(StrEnum):
    ANSWERED = "answered"
    PREFER_NOT_TO_ANSWER = "prefer_not_to_answer"


class SharePolicy(StrEnum):
    """When protected self-identification answers may be disclosed on applications."""

    ASK_EACH_TIME = "ask_each_time"
    ALWAYS = "always"
    NEVER = "never"


class ApplicationAnswer(UUIDPrimaryKey, Timestamps, Base):
    """A reusable answer to a common application question. Answer text is encrypted at rest."""

    __tablename__ = "application_answers"
    __table_args__ = (
        UniqueConstraint("user_id", "question_key", name="uq_application_answers_user_key"),
        Index("ix_application_answers_user", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    question_key: Mapped[str] = mapped_column(String(100), nullable=False)
    # Stored for custom questions; catalog questions take their text from the catalog.
    question: Mapped[str] = mapped_column(String(500), nullable=False)
    answer_encrypted: Mapped[str | None] = mapped_column(Text)
    answer_state: Mapped[str] = mapped_column(String(32), nullable=False)
    sensitivity_level: Mapped[str] = mapped_column(String(16), nullable=False)
    share_policy: Mapped[str | None] = mapped_column(String(16))
