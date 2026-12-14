"""Find the oldest work activity without scanning the entire retained window."""

from alembic import op

revision = "102ddc04518f"
down_revision = "c649ad37fa81"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS work_activity_expiry_idx")
        op.execute("CREATE INDEX CONCURRENTLY work_activity_expiry_idx ON work_activity (occurred_at, id)")


def downgrade() -> None:
    op.drop_index("work_activity_expiry_idx", table_name="work_activity")
