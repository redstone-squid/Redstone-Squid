"""Cancel pending record embeddings without touching existing vectors."""

from alembic import op

revision = "c649ad37fa81"
down_revision = "e108efc3925b"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.execute("""
        DELETE FROM search_embedding_queue q USING search_documents d
        WHERE q.document_id = d.id AND d.resource_kind = 'record'
    """)


def downgrade() -> None:
    op.execute("""
        INSERT INTO search_embedding_queue (document_id, source_hash)
        SELECT id, embedding_hash FROM search_documents
        WHERE resource_kind = 'record' AND embedding IS NULL AND embedding_text <> ''
        ON CONFLICT DO NOTHING
    """)
