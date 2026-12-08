"""Link build iterations to their predecessor."""

from alembic import op

revision = "b12cff40a0e9"
down_revision = "c14a3062ef59"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("submission_drafts", "builds"):
        op.execute(f"""
            ALTER TABLE {table}
            ADD COLUMN predecessor_id bigint REFERENCES builds(id),
            ADD COLUMN iteration_note text,
            ADD CONSTRAINT {table}_iteration_check CHECK (
                (predecessor_id IS NULL AND iteration_note IS NULL) OR
                (predecessor_id IS NOT NULL AND iteration_note IS NOT NULL AND
                 length(btrim(iteration_note)) BETWEEN 1 AND 500)
            )
        """)
    op.execute("CREATE INDEX builds_predecessor_idx ON builds(predecessor_id) WHERE predecessor_id IS NOT NULL")


def downgrade() -> None:
    for table in ("submission_drafts", "builds"):
        op.execute(f"ALTER TABLE {table} DROP COLUMN predecessor_id, DROP COLUMN iteration_note")
