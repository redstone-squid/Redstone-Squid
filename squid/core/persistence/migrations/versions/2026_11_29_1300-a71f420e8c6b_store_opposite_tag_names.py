"""Store ordered names for the absence of a catalogue tag."""

from alembic import op

revision = "a71f420e8c6b"
down_revision = "f6c9dc25baac"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tag_definitions ADD COLUMN opposite_names text[] NOT NULL DEFAULT '{}'")
    # Imported restrictions can have legacy ID-based stable keys.
    op.execute("""
        UPDATE tag_definitions SET opposite_names = ARRAY['Slimeful', 'Uses Slime']
        WHERE authority = 'official' AND semantic_kind = 'restriction' AND value_type = 'none'
          AND (stable_key = 'no_slime_blocks' OR normalized_name IN ('no slime blocks', 'no slime', 'slimeless'))
    """)


def downgrade() -> None:
    op.drop_column("tag_definitions", "opposite_names")
