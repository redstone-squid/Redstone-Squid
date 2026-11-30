"""Allow tag definitions to apply to one Minecraft edition."""

import sqlalchemy as sa
from alembic import op

revision = "b48d7e02c3af"
down_revision = "945e2f0a61cd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tag_definitions", sa.Column("edition", sa.Text()))
    op.create_check_constraint("tag_definitions_edition_check", "tag_definitions", "edition IN ('Java', 'Bedrock')")


def downgrade() -> None:
    op.drop_column("tag_definitions", "edition")
