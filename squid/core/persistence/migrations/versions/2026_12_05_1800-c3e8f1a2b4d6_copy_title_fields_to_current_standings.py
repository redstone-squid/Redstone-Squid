"""Copy each title's category and criterion onto its current standings.

Listings and filter choices read every live standing. Joining all titles to reach
their category and criterion was most of their cost, so current rows carry both.
Titles never change either, so the copies cannot drift.
"""

from alembic import op

revision = "c3e8f1a2b4d6"
down_revision = "b5c71e9a3d20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE record_timeline_current ADD COLUMN category_id bigint, ADD COLUMN criterion text")
    op.execute("""
        UPDATE record_timeline_current c
        SET category_id = t.category_id, criterion = t.base_title
        FROM record_timeline_titles t
        WHERE t.id = c.title_id
    """)
    op.execute("""
        ALTER TABLE record_timeline_current
            ALTER COLUMN category_id SET NOT NULL,
            ALTER COLUMN criterion SET NOT NULL,
            ADD CONSTRAINT record_timeline_current_category_id_fkey
                FOREIGN KEY (category_id) REFERENCES record_categories (id) ON DELETE RESTRICT
    """)
    op.create_index("record_timeline_current_category_idx", "record_timeline_current", ["category_id"])
    # Without statistics for the new columns, listings plan a page of categories as thousands of rows.
    op.execute("ANALYZE record_timeline_current, record_categories")


def downgrade() -> None:
    op.drop_index("record_timeline_current_category_idx", table_name="record_timeline_current")
    op.drop_column("record_timeline_current", "criterion")
    op.drop_column("record_timeline_current", "category_id")
