"""Index multilingual search values and spelling alternatives.

Keep documents and embeddings available while the worker rewrites their vectors.
The old vocabulary includes whole unsegmented titles, so regenerate it on refresh.
"""

from alembic import op

revision = "5ef37fb6461e"
down_revision = "61fec4634933"
branch_labels = None
depends_on = None

_REQUEUE = """
    SELECT public.upsert_search_projection_requests(resource_kind, array_agg(source_key), 'upsert')
    FROM public.search_documents
    GROUP BY resource_kind
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP INDEX public.search_documents_title_trgm_idx")
    op.execute("ALTER TABLE public.search_values ADD COLUMN locale text, ADD COLUMN unit_sequence text")
    op.execute("TRUNCATE public.search_terms")
    op.execute("ALTER TABLE public.search_terms ADD COLUMN grams text[] NOT NULL")
    op.execute("CREATE INDEX search_terms_grams_idx ON public.search_terms USING gin (grams)")
    op.execute("CREATE INDEX search_terms_prefix_idx ON public.search_terms (term text_pattern_ops)")
    op.execute(_REQUEUE)


def downgrade() -> None:
    op.execute("DROP INDEX public.search_terms_prefix_idx")
    op.execute("TRUNCATE public.search_terms")
    op.execute("ALTER TABLE public.search_terms DROP COLUMN grams")
    op.execute("ALTER TABLE public.search_values DROP COLUMN locale, DROP COLUMN unit_sequence")
    op.execute("""
        CREATE INDEX search_documents_title_trgm_idx
        ON public.search_documents USING gin (normalized_title gin_trgm_ops)
    """)
    op.execute(_REQUEUE)
