"""Store repository metadata, never user-supplied Git credentials."""

import sqlalchemy as sa
from alembic import op

revision = "043_repo"
down_revision = "042_email"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("projects", sa.Column("repository", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("projects", "repository")
