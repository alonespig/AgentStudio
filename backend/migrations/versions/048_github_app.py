"""GitHub App registration and single-use per-session OAuth challenges."""

import sqlalchemy as sa
from alembic import op

revision = "048_github_app"
down_revision = "047_ci"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("login_sessions", sa.Column("github_flow", sa.String()))
    op.create_table(
        "github_apps",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column("client_id", sa.String(), nullable=False),
        sa.Column("encrypted_secret", sa.String(), nullable=False),
    )


def downgrade():
    op.drop_table("github_apps")
    op.drop_column("login_sessions", "github_flow")
