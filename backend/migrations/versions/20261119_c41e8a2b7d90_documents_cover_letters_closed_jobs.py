"""documents for the browser agent, cover letters, review setting

Revision ID: c41e8a2b7d90
Revises: 2296425a0604
Create Date: 2026-11-19 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c41e8a2b7d90"
down_revision: str | None = "2296425a0604"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("browser_sessions", sa.Column("provider_workspace_id", sa.String(128)))
    op.add_column(
        "browser_sessions",
        sa.Column(
            "uploaded_files",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column("applications", sa.Column("cover_letter_status", sa.String(16)))
    op.add_column("applications", sa.Column("cover_letter", sa.Text()))
    op.add_column("applications", sa.Column("cover_letter_error", sa.String(500)))
    op.add_column("applications", sa.Column("cover_letter_approved_at", sa.DateTime(timezone=True)))
    op.add_column(
        "users",
        sa.Column(
            "review_cover_letters", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "review_cover_letters")
    for column in (
        "cover_letter_approved_at",
        "cover_letter_error",
        "cover_letter",
        "cover_letter_status",
    ):
        op.drop_column("applications", column)
    op.drop_column("browser_sessions", "uploaded_files")
    op.drop_column("browser_sessions", "provider_workspace_id")
