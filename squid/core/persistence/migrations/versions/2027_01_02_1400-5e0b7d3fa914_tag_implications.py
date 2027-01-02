"""Say which tags imply others on each kind of build.

`is_a` and `implies` meant the same thing, so tag_implications replaces both and adds the build kind.
Incompatible tags were never read from the database, so git alone keeps them.

Revision ID: 5e0b7d3fa914
Revises: c2f6a8017be3
Create Date: 2027-01-02 14:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5e0b7d3fa914"
down_revision: str | Sequence[str] | None = "c2f6a8017be3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False


def upgrade() -> None:
    op.create_table(
        "tag_implications",
        sa.Column("source_tag_id", sa.BigInteger(), nullable=False),
        sa.Column("target_tag_id", sa.BigInteger(), nullable=False),
        sa.Column("build_kind", sa.Text(), nullable=False),
        sa.CheckConstraint("source_tag_id <> target_tag_id", name="tag_implications_distinct_check"),
        sa.ForeignKeyConstraint(
            ["source_tag_id"], ["tag_definitions.id"], name="tag_implications_source_fkey", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["target_tag_id"], ["tag_definitions.id"], name="tag_implications_target_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("source_tag_id", "target_tag_id", "build_kind"),
        comment="A tag that is true of every build of one kind with another tag.",
    )
    op.create_index("tag_implications_target_idx", "tag_implications", ["target_tag_id"])
    op.execute("""
        INSERT INTO tag_implications (source_tag_id, target_tag_id, build_kind)
        SELECT DISTINCT source_tag_id, target_tag_id, kind
        FROM tag_relations
        CROSS JOIN unnest(ARRAY['door', 'entrance', 'extender', 'utility', 'flying_machine', 'other']) AS kind
        WHERE relation_kind IN ('is_a', 'implies')
    """)
    for event in ("INSERT", "DELETE"):
        op.execute(f"""
            CREATE TRIGGER tag_implications_enqueue_records_{event.lower()}
            AFTER {event} ON public.tag_implications
            FOR EACH ROW
            EXECUTE FUNCTION public.enqueue_record_tag_change()
        """)
    op.drop_table("tag_relations")


def downgrade() -> None:
    """Restore an empty tag_relations, which the older release's tag sync fills."""
    op.create_table(
        "tag_relations",
        sa.Column("source_tag_id", sa.BigInteger(), nullable=False),
        sa.Column("relation_kind", sa.Text(), nullable=False),
        sa.Column("target_tag_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("relation_kind IN ('implies', 'incompatible', 'is_a')", name="tag_relations_kind_check"),
        sa.CheckConstraint("source_tag_id <> target_tag_id", name="tag_relations_distinct_check"),
        sa.ForeignKeyConstraint(
            ["source_tag_id"], ["tag_definitions.id"], name="tag_relations_source_fkey", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["target_tag_id"], ["tag_definitions.id"], name="tag_relations_target_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("source_tag_id", "relation_kind", "target_tag_id"),
        comment="A semantic relationship between official restrictions.",
    )
    op.create_index("tag_relations_target_idx", "tag_relations", ["target_tag_id"])
    op.drop_table("tag_implications")
