"""Private per-run workspace checkpoints."""

import sqlalchemy as sa
from alembic import op

revision = "051_drafts"
down_revision = "050_assets"


def upgrade():
    op.create_table(
        "run_drafts",
        sa.Column(
            "run_id",
            sa.Integer(),
            sa.ForeignKey("runs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("actor", sa.String(16), primary_key=True),
        sa.Column("base", sa.String(64), nullable=False),
        sa.Column("edits", sa.JSON(), nullable=False),
        sa.Column("saved", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("run_drafts")
