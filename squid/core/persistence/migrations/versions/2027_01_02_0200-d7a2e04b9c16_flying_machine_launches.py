"""Keep how to start a flying machine with its schematic."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d7a2e04b9c16"
down_revision = "5b0e9c47d2a8"
branch_labels = None
depends_on = None
compatible_with_parent = True

_COMMENTS = {
    "build_schematics": "How to start a flying machine, as a person wrote it: each launch is a list of steps.\n\n"
    "Empty if nobody has. The launches that an engine found are in `simulations`.",
    "submission_schematic_sources": "How the submitter says to start a flying machine, "
    "in the form that `build_schematics` keeps.",
}
_OLD_RESULT = "A door's timing with the control uses that reproduce it, or a flying machine's movement modes."
_NEW_RESULT = (
    "A door's timing with the control uses that reproduce it, "
    "or a flying machine's movement modes and the launch behind each."
)

# Text in each function before and after this migration, and how often it occurs.
_CHANGES = (
    (
        "build_history_snapshot_v1(bigint)",
        "'withdrawn_at', r.withdrawn_at) ORDER BY",
        "'withdrawn_at', r.withdrawn_at) || CASE WHEN r.launches = '[]' THEN '{}' "
        "ELSE jsonb_build_object('launches', r.launches) END ORDER BY",
        1,
    ),
    ("capture_build_edit_trigger()", "'published_at','withdrawn_at']", "'published_at','withdrawn_at','launches']", 2),
)


def upgrade() -> None:
    for table, comment in _COMMENTS.items():
        op.add_column(
            table,
            sa.Column(
                "launches",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text("'[]'::jsonb"),
                nullable=False,
                comment=comment,
            ),
        )
        op.create_check_constraint(f"{table}_launches_check", table, "jsonb_typeof(launches) = 'array'")
    _comment_result(_OLD_RESULT, _NEW_RESULT)
    for signature, old, new, count in _CHANGES:
        _edit_function(signature, old, new, count)


def downgrade() -> None:
    for signature, old, new, count in _CHANGES:
        _edit_function(signature, new, old, count)
    _comment_result(_NEW_RESULT, _OLD_RESULT)
    for table in _COMMENTS:
        op.drop_column(table, "launches")


def _comment_result(old: str, new: str) -> None:
    op.alter_column(
        "schematic_simulations",
        "result",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        existing_nullable=False,
        existing_comment=old,
        comment=new,
    )


def _edit_function(signature: str, old: str, new: str, count: int) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        sa.text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": f"public.{signature}"}
    )
    if definition.count(old) != count:
        msg = f"public.{signature} is not the version that this migration changes."
        raise RuntimeError(msg)
    connection.exec_driver_sql(definition.replace(old, new).replace("%", "%%"))
