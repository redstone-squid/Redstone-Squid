"""Remove the per-filter count cache and its invalidation triggers."""

from alembic import op

revision = "e2aa4fe3c7b1"
down_revision = "d81f3b6e2a47"
branch_labels = None
depends_on = None

_SOURCES = (
    "build_credits",
    "build_tag_assignments",
    "creator_aliases",
    "record_timeline_current",
    "tag_definitions",
)


def upgrade() -> None:
    for source in _SOURCES:
        op.execute(f"DROP TRIGGER truncate_record_choice_cache ON public.{source}")
        op.execute(f"DROP TRIGGER invalidate_record_choice_cache ON public.{source}")
    op.execute("DROP FUNCTION public.invalidate_record_choice_cache()")
    op.drop_table("record_choice_cache")


def downgrade() -> None:
    op.execute("""
        CREATE TABLE public.record_choice_cache (
            id boolean PRIMARY KEY CONSTRAINT record_choice_cache_singleton CHECK (id),
            generation bigint NOT NULL,
            invalidated_by text,
            java jsonb,
            bedrock jsonb
        )
    """)
    op.create_table_comment("record_choice_cache", "The count payloads for the default all-time door listings.")
    op.execute("INSERT INTO public.record_choice_cache (id, generation) VALUES (true, 0)")
    op.execute("""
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
    """)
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
