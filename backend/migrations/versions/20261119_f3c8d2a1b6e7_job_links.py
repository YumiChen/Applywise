"""job links: postings users paste in

Revision ID: f3c8d2a1b6e7
Revises: e2a9c6d4b815
Create Date: 2026-11-19 23:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3c8d2a1b6e7"
down_revision: str | None = "e2a9c6d4b815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("url_key", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("method", sa.String(length=32), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('reading','added','closed','failed')", name=op.f("ck_job_links_status_valid")
        ),
        sa.CheckConstraint("mode IN ('review','shortlist')", name=op.f("ck_job_links_mode_valid")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "url_key", name="uq_job_links_user_url"),
    )
    op.create_index("ix_job_links_user_created", "job_links", ["user_id", "created_at"])
    op.create_index("ix_job_links_job_id", "job_links", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_job_links_job_id", table_name="job_links")
    op.drop_index("ix_job_links_user_created", table_name="job_links")
    op.drop_table("job_links")
