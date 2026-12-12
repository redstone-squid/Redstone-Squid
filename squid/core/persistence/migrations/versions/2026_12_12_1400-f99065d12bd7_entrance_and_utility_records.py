"""Invalidate entrance and utility standings when their builds change."""

import sqlalchemy as sa
from alembic import op

revision = "f99065d12bd7"
down_revision = "8fa7d1bb2603"
branch_labels = None
depends_on = None

_BEFORE = "('door', 'extender')"
_AFTER = "('door', 'extender', 'entrance', 'utility')"


_TAG_BEFORE = """
CREATE OR REPLACE FUNCTION public.enqueue_record_tag_change() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            INSERT INTO public.record_recompute_queue (scope_key, build_kind, reasons)
            VALUES ('door', 'door', '["tag_change"]'::jsonb),
                   ('extender', 'extender', '["tag_change"]'::jsonb)
            ON CONFLICT (scope_key) DO UPDATE SET
                enqueued_at = now(), available_at = now(),
                claimed_at = NULL, claim_token = NULL;
            RETURN NULL;
        END;
        $$;
"""
_TAG_AFTER = """
CREATE OR REPLACE FUNCTION public.enqueue_record_tag_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO public.record_recompute_queue (scope_key, build_kind, reasons)
    SELECT build_kind, build_kind, '["tag_change"]'::jsonb
    FROM public.record_input_generations ORDER BY build_kind
    ON CONFLICT (scope_key) DO UPDATE SET
        enqueued_at = now(), available_at = now(),
        claimed_at = NULL, claim_token = NULL;
    RETURN NULL;
END;
$$;
"""


def _change_kinds(before: str, after: str, tags_after: str) -> None:
    op.drop_constraint("record_input_generations_kind_check", "record_input_generations")
    op.create_check_constraint(
        "record_input_generations_kind_check", "record_input_generations", f"build_kind IN {after}"
    )
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('public.enqueue_build_change()'::regprocedure)")
    )
    assert definition is not None and definition.count(before) == 3
    op.execute(definition.replace(before, after))
    op.execute(tags_after)


def upgrade() -> None:
    _change_kinds(_BEFORE, _AFTER, _TAG_AFTER)
    op.execute("INSERT INTO record_input_generations (build_kind) VALUES ('entrance'), ('utility')")
    op.execute("""
        INSERT INTO record_recompute_queue (scope_key, build_kind, reasons)
        SELECT DISTINCT lower(category), lower(category), '["source_change"]'::jsonb
        FROM builds WHERE category IN ('Entrance', 'Utility')
        ON CONFLICT (scope_key) DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM record_recompute_queue WHERE build_kind IN ('entrance', 'utility')")
    op.execute("DELETE FROM record_input_generations WHERE build_kind IN ('entrance', 'utility')")
    _change_kinds(_AFTER, _BEFORE, _TAG_BEFORE)
