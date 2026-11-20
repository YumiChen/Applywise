"""browser session cost breakdown

Revision ID: 2296425a0604
Revises: 87f116a46caf
Create Date: 2026-11-19 15:05:52.837484
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "2296425a0604"
down_revision: str | None = "87f116a46caf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A run's cost from Browser Use is the agent's model cost only; browser time and proxy
    # traffic are billed per session, so they get their own columns.
    op.alter_column("browser_sessions", "cost_usd", new_column_name="agent_cost_usd")
    for column in ("browser_cost_usd", "proxy_cost_usd"):
        op.add_column(
            "browser_sessions",
            sa.Column(column, sa.Numeric(10, 4), nullable=False, server_default="0"),
        )
        op.alter_column("browser_sessions", column, server_default=None)


def downgrade() -> None:
    op.drop_column("browser_sessions", "proxy_cost_usd")
    op.drop_column("browser_sessions", "browser_cost_usd")
    op.alter_column("browser_sessions", "agent_cost_usd", new_column_name="cost_usd")
