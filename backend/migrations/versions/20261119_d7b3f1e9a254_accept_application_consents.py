"""user setting: let the browser agent accept application consents

Revision ID: d7b3f1e9a254
Revises: c41e8a2b7d90
Create Date: 2026-11-19 21:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7b3f1e9a254"
down_revision: str | None = "c41e8a2b7d90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "accept_application_consents",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "accept_application_consents")
