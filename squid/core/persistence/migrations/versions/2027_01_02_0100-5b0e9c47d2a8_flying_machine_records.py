"""Queue and publish records of flying machines."""

import sqlalchemy as sa
from alembic import op

revision = "5b0e9c47d2a8"
down_revision = "c81f5d3e7b92"
branch_labels = None
depends_on = None
compatible_with_parent = True

_KINDS = "'door', 'extender', 'entrance', 'utility'"
_CHECKS = (
    ("record_computation_runs", "record_computation_runs_build_kind_check"),
    ("record_input_generations", "record_input_generations_kind_check"),
    ("record_recompute_queue", "record_recompute_queue_build_kind_check"),
)


def upgrade() -> None:
    _replace_checks(f"{_KINDS}, 'flying_machine'")
    op.execute("INSERT INTO public.record_input_generations (build_kind) VALUES ('flying_machine')")
    # The new release's ranking version queues the first computation.
    _edit_queue_function(f"({_KINDS})", f"({_KINDS}, 'flying_machine')")


def downgrade() -> None:
    _edit_queue_function(f"({_KINDS}, 'flying_machine')", f"({_KINDS})")
    records = "SELECT r.id FROM public.records r WHERE r.build_kind = 'flying_machine'"
    connection = op.get_bind()
    if connection.scalar(sa.text(f"SELECT EXISTS ({records})")):
        msg = "Flying machine records are published, so this migration can't be undone."
        raise RuntimeError(msg)
    for table, _ in _CHECKS:
        op.execute(f"DELETE FROM public.{table} WHERE build_kind = 'flying_machine'")
    _replace_checks(_KINDS)


def _replace_checks(kinds: str) -> None:
    for table, name in _CHECKS:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"build_kind IN ({kinds})")


def _edit_queue_function(old: str, new: str) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        sa.text("SELECT pg_get_functiondef(CAST('public.enqueue_build_change()' AS regprocedure))")
    )
    if definition.count(old) != 3:
        msg = "public.enqueue_build_change() is not the version that this migration changes."
        raise RuntimeError(msg)
    connection.exec_driver_sql(definition.replace(old, new).replace("%", "%%"))
