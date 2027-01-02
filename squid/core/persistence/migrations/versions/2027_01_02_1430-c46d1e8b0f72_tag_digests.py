"""Remember which tag declarations were applied, so a tag edit redoes only what depends on it.

Each release now compares its own tag declarations with `tags_digest` and recomputes the kinds that
differ. The triggers that recomputed every kind after any write to an official tag go away.

Revision ID: c46d1e8b0f72
Revises: 5e0b7d3fa914
Create Date: 2027-01-02 14:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c46d1e8b0f72"
down_revision: str | Sequence[str] | None = "5e0b7d3fa914"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# The previous release relies on the dropped triggers.
compatible_with_parent = False


def upgrade() -> None:
    op.add_column(
        "tag_definitions",
        sa.Column(
            "declaration_digest",
            sa.Text(),
            nullable=True,
            comment="The declaration an official tag was last synced from, so a sync writes only tags that changed.",
        ),
    )
    op.add_column(
        "official_tag_syncs",
        sa.Column(
            "title_grammar",
            sa.Integer(),
            nullable=True,
            comment="The title rules it applied. Null for syncs from before this was kept.",
        ),
    )
    op.add_column(
        "record_input_generations",
        sa.Column(
            "tags_digest",
            sa.Text(),
            nullable=True,
            comment="The official tag declarations the kind was last queued for.",
        ),
    )
    for event in ("insert", "delete"):
        op.execute(f"DROP TRIGGER tag_implications_enqueue_records_{event} ON public.tag_implications")
    for event in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER tag_definitions_enqueue_records_{event} ON public.tag_definitions")


def downgrade() -> None:
    new = "(NEW.authority = 'official' AND NEW.semantic_kind <> 'showcase')"
    old = "(OLD.authority = 'official' AND OLD.semantic_kind <> 'showcase')"
    for event, condition in (("INSERT", new), ("UPDATE", f"{old} OR {new}"), ("DELETE", old)):
        op.execute(f"""
            CREATE TRIGGER tag_definitions_enqueue_records_{event.lower()}
            AFTER {event} ON public.tag_definitions
            FOR EACH ROW
            WHEN ({condition})
            EXECUTE FUNCTION public.enqueue_record_tag_change()
        """)
    for event in ("INSERT", "DELETE"):
        op.execute(f"""
            CREATE TRIGGER tag_implications_enqueue_records_{event.lower()}
            AFTER {event} ON public.tag_implications
            FOR EACH ROW
            EXECUTE FUNCTION public.enqueue_record_tag_change()
        """)
    op.drop_column("record_input_generations", "tags_digest")
    op.drop_column("official_tag_syncs", "title_grammar")
    op.drop_column("tag_definitions", "declaration_digest")
