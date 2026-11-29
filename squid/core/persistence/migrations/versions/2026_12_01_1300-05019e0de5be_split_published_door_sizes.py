"""Store published door openings as axes, so listings can filter size ranges."""

from alembic import op

revision = "05019e0de5be"
down_revision = "79a8dcfe2b13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE published_record_categories
            ADD COLUMN door_width integer,
            ADD COLUMN door_height integer,
            ADD COLUMN door_depth integer
    """)
    op.execute("""
        UPDATE published_record_categories
        SET door_width = split_part(door_size, 'x', 1)::integer,
            door_height = split_part(door_size, 'x', 2)::integer,
            door_depth = coalesce(nullif(split_part(door_size, 'x', 3), '')::integer, 1)
        WHERE door_size IS NOT NULL
    """)
    op.execute("ALTER TABLE published_record_categories DROP COLUMN door_size")
    op.execute(
        "COMMENT ON COLUMN published_record_categories.door_depth IS '1 for a flat opening; null for other kinds.'"
    )
    # The table's first migration left out the comment its model declares.
    op.execute("COMMENT ON TABLE published_record_categories IS 'One live category in a catalogue version scope.'")


def downgrade() -> None:
    op.execute("ALTER TABLE published_record_categories ADD COLUMN door_size text")
    op.execute("""
        UPDATE published_record_categories
        SET door_size = door_width || 'x' || door_height || CASE WHEN door_depth > 1 THEN 'x' || door_depth ELSE '' END
        WHERE door_width IS NOT NULL
    """)
    op.execute("""
        ALTER TABLE published_record_categories
            DROP COLUMN door_width,
            DROP COLUMN door_height,
            DROP COLUMN door_depth
    """)
