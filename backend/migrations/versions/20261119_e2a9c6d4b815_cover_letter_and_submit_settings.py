"""user settings: fill cover letters, submit applications automatically

Revision ID: e2a9c6d4b815
Revises: d7b3f1e9a254
Create Date: 2026-11-19 22:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2a9c6d4b815"
down_revision: str | None = "d7b3f1e9a254"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "fill_cover_letters", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "auto_submit_applications",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "auto_submit_applications")
    op.drop_column("users", "fill_cover_letters")
