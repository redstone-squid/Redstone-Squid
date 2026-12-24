"""Recompute records only for tags they compare.

Creating or editing a community tag queued a recompute of every record and door range.
"""

from alembic import op

revision = "c17a4e9d3b60"
down_revision = "5e9a2c7b4f18"
branch_labels = None
depends_on = None
compatible_with_parent = True

_OLD_CONFLICT = """
        enqueued_at = now(), available_at = now(),
        claimed_at = NULL, claim_token = NULL;"""
_NEW_CONFLICT = """
        reasons = EXCLUDED.reasons,
        enqueued_at = now(), available_at = now(), attempts = 0,
        claimed_at = NULL, claim_token = NULL, last_error = NULL;"""


def _replace_function(conflict: str) -> None:
    op.execute(f"""
CREATE OR REPLACE FUNCTION public.enqueue_record_tag_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO public.record_recompute_queue (scope_key, build_kind, reasons)
    SELECT build_kind, build_kind, '["tag_change"]'::jsonb
    FROM public.record_input_generations ORDER BY build_kind
    ON CONFLICT (scope_key) DO UPDATE SET{conflict}
    RETURN NULL;
END;
$$
""")


def _compared(row: str) -> str:
    return f"({row}.authority = 'official' AND {row}.semantic_kind <> 'showcase')"


def upgrade() -> None:
    _replace_function(_NEW_CONFLICT)
    op.execute("DROP TRIGGER tag_definitions_enqueue_records ON public.tag_definitions")
    for event, condition in (
        ("insert", _compared("NEW")),
        ("update", f"{_compared('OLD')} OR {_compared('NEW')}"),
        ("delete", _compared("OLD")),
    ):
        op.execute(f"""
CREATE TRIGGER tag_definitions_enqueue_records_{event}
AFTER {event.upper()} ON public.tag_definitions
FOR EACH ROW WHEN ({condition})
EXECUTE FUNCTION public.enqueue_record_tag_change()
""")


def downgrade() -> None:
    for event in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER tag_definitions_enqueue_records_{event} ON public.tag_definitions")
    op.execute("""
CREATE TRIGGER tag_definitions_enqueue_records
AFTER INSERT OR UPDATE OR DELETE ON public.tag_definitions
FOR EACH STATEMENT EXECUTE FUNCTION public.enqueue_record_tag_change()
""")
    _replace_function(_OLD_CONFLICT)
