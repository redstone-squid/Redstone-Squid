"""Let old door range snapshots be deleted, so range history can be trimmed.

Every recalculation kept its run and snapshot forever. Updates are still refused.
"""

from alembic import op

revision = "3b8e5d1f7c42"
down_revision = "c17a4e9d3b60"
branch_labels = None
depends_on = None
compatible_with_parent = True


def _replace_trigger(events: str) -> None:
    op.execute(f"""
CREATE OR REPLACE TRIGGER door_range_snapshots_immutable
BEFORE {events} ON public.door_range_snapshots
FOR EACH ROW EXECUTE FUNCTION public.reject_door_range_snapshot_mutation()
""")


def upgrade() -> None:
    _replace_trigger("UPDATE")


def downgrade() -> None:
    _replace_trigger("UPDATE OR DELETE")
