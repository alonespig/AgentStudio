"""Personal skills and agent presets."""

import sqlalchemy as sa
from alembic import op

revision = "050_assets"
down_revision = "049_rooms"


def upgrade():
    op.create_table(
        "assets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "owner_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            index=True,
            nullable=False,
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("revision", sa.String(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("payload", sa.JSON()),
        sa.UniqueConstraint("owner_id", "kind", "name", "revision"),
    )


def downgrade():
    op.drop_table("assets")
