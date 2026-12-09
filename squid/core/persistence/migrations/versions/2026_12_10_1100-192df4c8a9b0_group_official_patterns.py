"""Store the rules section for each official pattern."""

import sqlalchemy as sa
from alembic import op

revision = "192df4c8a9b0"
down_revision = "bc210c435aa7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tag_definitions", sa.Column("pattern_group", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("tag_definitions", "pattern_group")
