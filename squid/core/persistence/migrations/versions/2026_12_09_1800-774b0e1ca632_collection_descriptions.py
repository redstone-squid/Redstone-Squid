"""Store optional catalogue collection descriptions."""

from alembic import op

revision = "774b0e1ca632"
down_revision = "2e6d951b9f4a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE collections ADD COLUMN description text CONSTRAINT collections_description_length CHECK (length(description) <= 500)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE collections DROP COLUMN description")
