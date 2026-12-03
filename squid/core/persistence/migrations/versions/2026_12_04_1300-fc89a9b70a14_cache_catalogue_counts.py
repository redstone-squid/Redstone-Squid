"""Cache filter counts for the default records listings."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "fc89a9b70a14"
down_revision = "b3d58e1f7a24"
branch_labels = None
depends_on = None

_SOURCES = (
    "published_record_categories",
    "record_titles",
    "title_results",
    "title_holders",
    "tag_definitions",
    "build_tag_assignments",
    "build_credits",
    "creator_aliases",
)
_INVALIDATE = """
CREATE FUNCTION public.invalidate_record_choice_cache() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    transaction_id text := pg_current_xact_id()::text;
BEGIN
    UPDATE public.record_choice_cache
       SET generation = generation + 1, java = NULL, bedrock = NULL,
           invalidated_by = transaction_id
     WHERE invalidated_by IS DISTINCT FROM transaction_id;
    RETURN NULL;
END;
$$;
"""


def upgrade() -> None:
    op.create_table(
        "record_choice_cache",
        sa.Column("id", sa.Boolean(), primary_key=True),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("invalidated_by", sa.Text()),
        sa.Column("java", JSONB()),
        sa.Column("bedrock", JSONB()),
        sa.CheckConstraint("id", name="record_choice_cache_singleton"),
    )
    op.execute("INSERT INTO public.record_choice_cache (id, generation) VALUES (true, 0)")
    op.execute(_INVALIDATE)
    for source in _SOURCES:
        op.execute(f"""
            CREATE CONSTRAINT TRIGGER invalidate_record_choice_cache
            AFTER INSERT OR UPDATE OR DELETE ON public.{source}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION public.invalidate_record_choice_cache()
        """)
        op.execute(f"""
            CREATE TRIGGER truncate_record_choice_cache
            AFTER TRUNCATE ON public.{source}
            FOR EACH STATEMENT EXECUTE FUNCTION public.invalidate_record_choice_cache()
        """)


def downgrade() -> None:
    for source in _SOURCES:
        op.execute(f"DROP TRIGGER truncate_record_choice_cache ON public.{source}")
        op.execute(f"DROP TRIGGER invalidate_record_choice_cache ON public.{source}")
    op.execute("DROP FUNCTION public.invalidate_record_choice_cache()")
    op.drop_table("record_choice_cache")
