"""Persist the validated team plan, per-agent patches and event attribution."""

import sqlalchemy as sa
from alembic import op

revision = "045_team"
down_revision = "044_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("runs", sa.Column("team", sa.JSON(), nullable=True))
    op.add_column("runs", sa.Column("patches", sa.JSON(), nullable=True))
    op.add_column("run_events", sa.Column("actor", sa.String(36), nullable=True))


def downgrade():
    op.drop_column("run_events", "actor")
    op.drop_column("runs", "patches")
    op.drop_column("runs", "team")
