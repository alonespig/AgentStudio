"""Account-scoped repository credentials and run approval records."""

import sqlalchemy as sa
from alembic import op

revision = "046_delivery"
down_revision = "045_team"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("github_key", sa.String(), nullable=True))
    op.add_column("users", sa.Column("github_login", sa.String(), nullable=True))
    op.add_column("runs", sa.Column("issue", sa.JSON(), nullable=True))
    op.add_column("runs", sa.Column("delivery", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("runs", "delivery")
    op.drop_column("runs", "issue")
    op.drop_column("users", "github_login")
    op.drop_column("users", "github_key")
