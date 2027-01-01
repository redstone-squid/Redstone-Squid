"""Add flying machines and their movements, and move drafts to form 31."""

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "4c7be1905d3f"
down_revision = "b3d8f16e5a27"
branch_labels = None
depends_on = None
# The previous release cannot load a build of a kind that it does not know.
compatible_with_parent = False

_KINDS = ("door", "extender", "utility", "flying_machine", "entrance", "other")

_TRIGGERS = (
    "CREATE TRIGGER flying_machines_capture_edit BEFORE INSERT OR UPDATE OR DELETE ON public.flying_machines "
    "FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger()",
    "CREATE CONSTRAINT TRIGGER flying_machines_category_subtype_check "
    "AFTER INSERT OR DELETE OR UPDATE OF build_id ON public.flying_machines DEFERRABLE INITIALLY DEFERRED "
    "FOR EACH ROW EXECUTE FUNCTION public.enforce_build_category_subtype()",
    "CREATE TRIGGER flying_machines_reject_truncate BEFORE TRUNCATE ON public.flying_machines "
    "FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger()",
    "CREATE TRIGGER flying_machine_modes_capture_edit BEFORE INSERT OR UPDATE OR DELETE "
    "ON public.flying_machine_modes FOR EACH ROW EXECUTE FUNCTION public.capture_build_edit_trigger()",
    "CREATE TRIGGER flying_machine_modes_enqueue_build_change AFTER INSERT OR DELETE OR UPDATE "
    "ON public.flying_machine_modes FOR EACH ROW EXECUTE FUNCTION public.enqueue_build_change()",
    "CREATE TRIGGER flying_machine_modes_reject_truncate BEFORE TRUNCATE ON public.flying_machine_modes "
    "FOR EACH STATEMENT EXECUTE FUNCTION public.capture_build_edit_trigger()",
)

# Each pair is text in the function before and after this migration.
_SUBTYPE_CHANGES = (
    ("    other_count integer;\n", "    flying_machine_count integer;\n    other_count integer;\n"),
    (
        "            (SELECT count(*) FROM public.other_builds",
        "            (SELECT count(*) FROM public.flying_machines WHERE build_id = target_id),\n"
        "            (SELECT count(*) FROM public.other_builds",
    ),
    (
        "utility_count, entrance_count, other_count;",
        "utility_count, entrance_count, flying_machine_count, other_count;",
    ),
    (
        "            WHEN 'other' THEN 'other_builds'\n",
        "            WHEN 'flying_machine' THEN 'flying_machines'\n            WHEN 'other' THEN 'other_builds'\n",
    ),
    ("entrance_count + other_count = CASE", "entrance_count + flying_machine_count + other_count = CASE"),
    (
        "                WHEN 'other_builds' THEN other_count\n",
        "                WHEN 'flying_machines' THEN flying_machine_count\n"
        "                WHEN 'other_builds' THEN other_count\n",
    ),
    ("'entrances=%s, other_builds=%s'", "'entrances=%s, flying_machines=%s, other_builds=%s'"),
    (
        "entrance_count,\n                    other_count",
        "entrance_count,\n                    flying_machine_count, other_count",
    ),
)
_SNAPSHOT_CHANGES = (
    (
        "WHERE e.build_id = b.id AND b.category = 'Entrance')\n",
        "WHERE e.build_id = b.id AND b.category = 'Entrance'),\n"
        "    'flying_machines', (SELECT jsonb_build_object('modes', COALESCE((SELECT jsonb_agg(jsonb_build_object("
        "'displacement', jsonb_build_array(m.dx, m.dy, m.dz), 'cycle_time', m.cycle_time, 'push_limit', m.push_limit, "
        "'pinhole_size', m.pinhole_size) ORDER BY m.speed DESC, m.cycle_time, m.dx, m.dy, m.dz) "
        "FROM public.flying_machine_modes m WHERE m.build_id = f.build_id), '[]'::jsonb)) "
        "FROM public.flying_machines f WHERE f.build_id = b.id)\n",
    ),
)


def upgrade() -> None:
    _allow_kinds(_KINDS)
    op.create_table(
        "flying_machines",
        sa.Column("build_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["build_id"], ["builds.id"], name="flying_machines_build_id_fkey", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("build_id", name="flying_machines_pkey"),
        comment="A machine that keeps moving by itself.",
    )
    op.create_table(
        "flying_machine_modes",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("build_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "dx", sa.Integer(), nullable=False, comment="Blocks moved each cycle, along the axes of the schematic."
        ),
        sa.Column("dy", sa.Integer(), nullable=False),
        sa.Column("dz", sa.Integer(), nullable=False),
        sa.Column(
            "cycle_time",
            sa.Numeric(),
            nullable=False,
            comment="Game ticks between repeats. Some machines need more than a bigint holds.",
        ),
        sa.Column("push_limit", sa.Integer(), comment="The most blocks that one piston moves at once."),
        sa.Column(
            "pinhole_size",
            sa.Integer(),
            comment="How many cells of a wall across its path must be open for the machine to fit through.",
        ),
        sa.Column(
            "speed",
            sa.Numeric(),
            sa.Computed("20.0 * (abs(dx) + abs(dy) + abs(dz)) / cycle_time", persisted=True),
            nullable=False,
            comment="Blocks per second, adding the blocks moved along each axis.",
        ),
        sa.CheckConstraint("dx <> 0 OR dy <> 0 OR dz <> 0", name="flying_machine_modes_moves"),
        sa.CheckConstraint(
            "cycle_time >= 1 AND cycle_time = trunc(cycle_time)", name="flying_machine_modes_cycle_check"
        ),
        sa.CheckConstraint("push_limit >= 1 AND pinhole_size >= 1", name="flying_machine_modes_facts_positive"),
        sa.ForeignKeyConstraint(
            ["build_id"], ["flying_machines.build_id"], name="flying_machine_modes_build_id_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="flying_machine_modes_pkey"),
        sa.UniqueConstraint("build_id", "dx", "dy", "dz", "cycle_time", name="flying_machine_modes_movement_key"),
        comment="One movement that a flying machine can repeat. Records rank these, so a saved one keeps its ID.",
    )
    _edit_function("enforce_build_category_subtype()", _SUBTYPE_CHANGES)
    _edit_function("build_history_snapshot_v1(bigint)", _SNAPSHOT_CHANGES)
    for trigger in _TRIGGERS:
        op.execute(trigger)
    _move_form(30, 31)


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM builds WHERE category = 'flying_machine')")):
        msg = "Move the flying machines to another category before downgrading."
        raise RuntimeError(msg)
    _move_form(31, 30)
    op.execute("DELETE FROM tag_applicabilities WHERE build_kind = 'flying_machine'")
    _edit_function("build_history_snapshot_v1(bigint)", tuple((new, old) for old, new in _SNAPSHOT_CHANGES))
    _edit_function("enforce_build_category_subtype()", tuple((new, old) for old, new in _SUBTYPE_CHANGES))
    op.drop_table("flying_machine_modes")
    op.drop_table("flying_machines")
    _allow_kinds(tuple(kind for kind in _KINDS if kind != "flying_machine"))


def _allow_kinds(kinds: tuple[str, ...]) -> None:
    op.drop_constraint("builds_category_check", "builds", type_="check")
    allowed = ", ".join(f"'{kind}'" for kind in kinds)
    op.create_check_constraint("builds_category_check", "builds", f"category IN ({allowed})")


def _edit_function(signature: str, changes: tuple[tuple[str, str], ...]) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        sa.text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": f"public.{signature}"}
    )
    for old, new in changes:
        if definition.count(old) != 1:
            msg = f"public.{signature} is not the version that this migration changes."
            raise RuntimeError(msg)
        definition = definition.replace(old, new)
    connection.exec_driver_sql(definition.replace("%", "%%"))


def _digest(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _move_form(source: int, target: int) -> None:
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
