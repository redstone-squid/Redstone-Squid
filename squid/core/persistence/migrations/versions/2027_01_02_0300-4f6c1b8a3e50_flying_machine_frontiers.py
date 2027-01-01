"""Publish the first speed-size frontiers of flying machines without announcing them."""

from alembic import op

revision = "4f6c1b8a3e50"
down_revision = "d7a2e04b9c16"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    # The new release's ranking version queues the computation that sets it again.
    _set_baselined("false")


def downgrade() -> None:
    _set_baselined("true")


def _set_baselined(value: str) -> None:
    op.execute(
        f"UPDATE public.record_input_generations SET frontier_baselined = {value} WHERE build_kind = 'flying_machine'"
    )
