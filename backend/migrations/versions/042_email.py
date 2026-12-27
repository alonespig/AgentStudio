"""Use email credentials, require password rotation and store project settings."""

import sqlalchemy as sa
from alembic import op

revision = "042_email"
down_revision = "0e8134c23016"
branch_labels = None
depends_on = None


def upgrade():
    # Preserve legacy IDs and project ownership. An existing username must be
    # explicitly mapped to an email by the operator before the switch.
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM users WHERE username NOT LIKE '%@%')")
    ):
        raise RuntimeError(
            "Legacy accounts require an explicit username-to-email mapping before migration."
        )
    op.alter_column("users", "username", new_column_name="email", type_=sa.String(254))
    op.add_column(
        "users",
        sa.Column(
            "must_change_password",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
    )
    op.add_column(
        "projects", sa.Column("skills", sa.JSON(), server_default="[]", nullable=False)
    )
    op.create_table(
        "providers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("vendor", sa.String(32), nullable=False),
        sa.Column("encrypted_key", sa.String(), nullable=False),
        sa.Column("suffix", sa.String(4), nullable=False),
        sa.Column("models", sa.JSON(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("owner_id", "vendor"),
    )


def downgrade():
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM users WHERE length(email)>32)")
    ):
        raise RuntimeError("Cannot safely shorten existing email addresses")
    op.drop_table("providers")
    op.drop_column("projects", "skills")
    op.drop_column("users", "must_change_password")
    op.alter_column("users", "email", new_column_name="username", type_=sa.String(32))
