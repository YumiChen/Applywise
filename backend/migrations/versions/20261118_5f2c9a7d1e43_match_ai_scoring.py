"""match scoring: decision model replaces LLM explanations

Revision ID: 5f2c9a7d1e43
Revises: 0d344e8ab2e1
Create Date: 2026-11-18 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5f2c9a7d1e43"
down_revision: str | None = "0d344e8ab2e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("job_matches", "llm_explanation")
    # Old values named the explanation model, not a scoring model.
    op.execute("UPDATE job_matches SET explanation_model = NULL")
    op.alter_column("job_matches", "explanation_model", new_column_name="scoring_model")


def downgrade() -> None:
    op.alter_column("job_matches", "scoring_model", new_column_name="explanation_model")
    op.add_column("job_matches", sa.Column("llm_explanation", sa.Text(), nullable=True))
