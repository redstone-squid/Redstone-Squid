"""Record when Minecraft releases shipped and whether compatibility carries into them."""

import sqlalchemy as sa
from alembic import op

revision = "fa31480c96f2"
down_revision = "0e4f7329a169"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("versions", sa.Column("released_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "versions", sa.Column("breaks_compatibility", sa.Boolean(), nullable=False, server_default=sa.false())
    )


def downgrade() -> None:
    op.drop_column("versions", "breaks_compatibility")
    op.drop_column("versions", "released_at")
