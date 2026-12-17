"""Store each record document's catalogue order, so record listings page through an index."""

from alembic import op

revision = "4b9e2c7a1d53"
down_revision = "7e4a9c2d6b18"
branch_labels = None
depends_on = None
# The previous release ignores the column. Records it writes sort last until rewritten.
compatible_with_parent = True


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.search_documents ADD COLUMN catalogue_order text;
        COMMENT ON COLUMN public.search_documents.catalogue_order
            IS 'A record''s category catalogue order, so record listings can page through an index.';
    """)
    # Only title, status and document_data changes enqueue dependents, so this enqueues nothing.
    op.execute("""
        UPDATE public.search_documents d
        SET catalogue_order = c.catalogue_order
        FROM public.record_categories c
        WHERE d.resource_kind = 'record' AND c.id = (d.document_data ->> 'category_id')::bigint
    """)
    op.execute("""
        CREATE INDEX search_documents_catalogue_order_idx
        ON public.search_documents (resource_kind, catalogue_order, normalized_title, id)
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE public.search_documents DROP COLUMN catalogue_order")
