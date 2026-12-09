"""Find documents matching a keyword without loading their field values."""

from alembic import op

revision = "bdef458013ca"
down_revision = "e98afe3bc162"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        # An interrupted concurrent build can leave an invalid index with this name.
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS search_values_document_keyword_idx")
        op.execute("""
            CREATE INDEX CONCURRENTLY search_values_document_keyword_idx
            ON search_values (field_name, normalized_text, document_id)
            WHERE holder_build_id IS NULL AND normalized_text IS NOT NULL
        """)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS search_values_document_keyword_idx")
