"""Sandbox checks, CI polling leases, and repair provenance."""

import sqlalchemy as sa
from alembic import op

revision = "047_ci"
down_revision = "046_delivery"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("checks", "repair"):
        op.add_column("runs", sa.Column(name, sa.JSON(), nullable=True))
    op.add_column(
        "runs", sa.Column("ci_next", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index("ix_runs_ci_next", "runs", ["ci_next"])


def downgrade():
    op.drop_index("ix_runs_ci_next", table_name="runs")
    for name in ("ci_next", "repair", "checks"):
        op.drop_column("runs", name)
