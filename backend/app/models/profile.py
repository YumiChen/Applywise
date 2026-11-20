import uuid
from typing import Any

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey


class UserProfile(UUIDPrimaryKey, Timestamps, Base):
    """Personal details used on applications. One row per user.

    Career facts (experience, skills, education…) live in the user's resumes; the *active*
    approved master resume is the career profile used for matching and tailoring.
    """

    __tablename__ = "user_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    legal_name: Mapped[str | None] = mapped_column(String(200))
    preferred_name: Mapped[str | None] = mapped_column(String(200))
    pronouns: Mapped[str | None] = mapped_column(String(64))
    # {email, phone, address_line1, address_line2, city, region, postal_code, country, links: []}
    contact_information: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    career_summary: Mapped[str | None] = mapped_column(Text)
