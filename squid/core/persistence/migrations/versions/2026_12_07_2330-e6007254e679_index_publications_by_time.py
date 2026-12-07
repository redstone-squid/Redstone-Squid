"""Index record publications by time, so recent holder changes read the newest first."""

from alembic import op

revision = "e6007254e679"
down_revision = "e7b2c94d1a60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("record_timeline_publications_time_idx", "record_timeline_publications", ["published_at"])


def downgrade() -> None:
    op.drop_index("record_timeline_publications_time_idx", table_name="record_timeline_publications")
