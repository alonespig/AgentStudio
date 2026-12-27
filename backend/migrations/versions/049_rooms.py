"""Portable Git workspaces and conversation runs."""

import sqlalchemy as sa
from alembic import op

revision = "049_rooms"
down_revision = "048_github_app"


def upgrade():
    op.create_table(
        "rooms",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id"),
            index=True,
            nullable=False,
        ),
        sa.Column(
            "owner_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            index=True,
            nullable=False,
        ),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("repository", sa.JSON()),
        sa.Column("pinned", sa.Boolean(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("memory", sa.String(), nullable=False),
        sa.Column("updated", sa.DateTime(timezone=True), nullable=False),
        sa.Column("branches", sa.JSON(), nullable=False),
        sa.Column("bundle", sa.LargeBinary(), nullable=False),
    )
    op.add_column(
        "runs",
        sa.Column(
            "room_id", sa.Integer(), sa.ForeignKey("rooms.id", ondelete="CASCADE")
        ),
    )
    op.create_index("ix_runs_room_id", "runs", ["room_id"])
    op.add_column("runs", sa.Column("session", sa.JSON()))


def downgrade():
    op.drop_column("runs", "session")
    op.drop_column("runs", "room_id")
    op.drop_table("rooms")
