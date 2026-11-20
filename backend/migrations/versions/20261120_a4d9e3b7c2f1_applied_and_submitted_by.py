"""jobs marked applied elsewhere; who submitted an application

Revision ID: a4d9e3b7c2f1
Revises: f3c8d2a1b6e7
Create Date: 2026-11-20 00:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4d9e3b7c2f1"
down_revision: str | None = "f3c8d2a1b6e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = "decision IN ('shortlisted','rejected','selected','approved_for_preparation')"
_NEW = "decision IN ('shortlisted','rejected','selected','approved_for_preparation','applied')"


def upgrade() -> None:
    op.drop_constraint("decision_valid", "job_reviews", type_="check")
    op.create_check_constraint("decision_valid", "job_reviews", _NEW)
    op.add_column(
        "job_reviews",
        sa.Column(
            "applied_elsewhere", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    op.add_column("applications", sa.Column("submitted_by", sa.String(length=16), nullable=True))
    # Everything submitted so far was submitted by the AI.
    op.execute("UPDATE applications SET submitted_by = 'ai' WHERE status = 'submitted'")


def downgrade() -> None:
    op.drop_column("applications", "submitted_by")
    op.drop_column("job_reviews", "applied_elsewhere")
    op.execute("DELETE FROM job_reviews WHERE decision = 'applied'")
    op.drop_constraint("decision_valid", "job_reviews", type_="check")
    op.create_check_constraint("decision_valid", "job_reviews", _OLD)
