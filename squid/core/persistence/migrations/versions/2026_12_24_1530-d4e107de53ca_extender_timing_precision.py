"""Preserve approximate extender timings and move drafts to form 26."""

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "d4e107de53ca"
down_revision = "a1952cf83b42"
branch_labels = None
depends_on = None

_FLAGS = tuple(
    name + "_approximate"
    for name in ("extension_time", "retraction_time", "extension_reset_time", "retraction_reset_time")
)
_OLD = "'retraction_reset_time', d.retraction_reset_time"
_NEW = _OLD + "".join(f", '{name}', d.{name}" for name in _FLAGS)


def _snapshot(before: str, after: str) -> None:
    definition = op.get_bind().scalar(
        sa.text("SELECT pg_get_functiondef('public.build_history_snapshot_v1(bigint)'::regprocedure)")
    )
    if not definition or before not in definition:
        msg = "Unexpected extender history projection"
        raise RuntimeError(msg)
    op.get_bind().exec_driver_sql(definition.replace(before, after))


def _digest(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _move_form(source: int, target: int) -> None:
    # All new fields are optional. The draft's answers and revision fence stay intact.
    connection = op.get_bind()
    connection.execute(
        sa.text("UPDATE submission_drafts SET schema_revision = :target WHERE schema_revision = :source"),
        {"source": source, "target": target},
    )
    rows = connection.execute(
        sa.text(
            "SELECT id, payload, payload_sha256 FROM submission_finalization_jobs "
            "WHERE status IN ('pending', 'claimed') AND (payload->>'schema_revision')::integer = :source FOR UPDATE"
        ),
        {"source": source},
    ).all()
    if not rows:
        return
    op.execute("ALTER TABLE submission_finalization_inputs DISABLE TRIGGER submission_finalization_inputs_immutable")
    for job_id, payload, digest in rows:
        if _digest(payload) != digest:
            msg = "Cannot migrate a finalization payload with a conflicting digest"
            raise RuntimeError(msg)
        payload["schema_revision"] = target
        for table, key in (("submission_finalization_jobs", "id"), ("submission_finalization_inputs", "job_id")):
            connection.execute(
                sa.text(
                    f"UPDATE {table} SET payload = CAST(:payload AS jsonb), payload_sha256 = :sha WHERE {key} = :id"
                ),
                {"payload": json.dumps(payload), "sha": _digest(payload), "id": job_id},
            )
    op.execute("ALTER TABLE submission_finalization_inputs ENABLE TRIGGER submission_finalization_inputs_immutable")


def upgrade() -> None:
    for name in _FLAGS:
        op.add_column("extenders", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false()))
    _snapshot(_OLD, _NEW)
    _move_form(25, 26)


def downgrade() -> None:
    _move_form(26, 25)
    _snapshot(_NEW, _OLD)
    for name in reversed(_FLAGS):
        op.drop_column("extenders", name)
