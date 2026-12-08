"""Add public discovery and retain link access for previously shared collections."""

from alembic import op

revision = "642eba9f13cd"
down_revision = "559e0a7d3c42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE collections RENAME COLUMN public TO visibility")
    op.execute("""
        ALTER TABLE collections ALTER COLUMN visibility TYPE varchar(8)
        USING (CASE WHEN visibility THEN 'unlisted' ELSE 'private' END)
    """)
    op.create_check_constraint(
        "collections_visibility_check", "collections", "visibility IN ('private', 'unlisted', 'public')"
    )


def downgrade() -> None:
    op.drop_constraint("collections_visibility_check", "collections", type_="check")
    op.execute("ALTER TABLE collections ALTER COLUMN visibility TYPE boolean USING (visibility <> 'private')")
    op.execute("ALTER TABLE collections RENAME COLUMN visibility TO public")
