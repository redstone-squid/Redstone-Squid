"""Keep what an expandable or tileable door's example measures apart from the door, and move drafts to form 30.

Revision ID: c5d2e8f41a73
Revises: 7c1e5a90d3f6
Create Date: 2026-12-28 23:00:00
"""

import hashlib
import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "c5d2e8f41a73"
down_revision: str | Sequence[str] | None = "7c1e5a90d3f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False

_EXPANDABLE = ("expandable", "infinitely_expandable", "finitely_expandable")
_TILEABLE = ("tileable", "full_tileable", "semi_tileable")

_TIMINGS = {
    "normal_opening_time": "opening_time",
    "normal_closing_time": "closing_time",
    "visible_opening_time": "opening_visible_time",
    "visible_closing_time": "closing_visible_time",
    "opening_reset_time": "opening_reset_time",
    "closing_reset_time": "closing_reset_time",
}
"""Each timing's name in a scaling document and its column in `entrances`."""

_SQL = Path(__file__).resolve().parents[1] / "sql"
_CLEAR_BUILD_EDIT = (
    "SELECT set_config('squid.build_edit_context', '', true), set_config('squid.build_edit_finalized', '', true)"
)
_SNAPSHOT = "CREATE FUNCTION public.build_history_snapshot_v1("

_FORM = """
    CASE
        WHEN jsonb_path_exists({answers}, '$.restrictions[*] ? (@ == "tileable" || @ == "full_tileable" || @ == "semi_tileable")')
            THEN 'tileable'
        WHEN jsonb_typeof({answers} -> 'door_expansion') = 'object'
            OR jsonb_path_exists({answers}, '$.restrictions[*] ? (@ == "expandable" || @ == "infinitely_expandable" || @ == "finitely_expandable")')
            THEN 'expandable'
        ELSE 'fixed'
    END
"""
"""The "Sizes" answer that a draft's other answers amount to."""


def upgrade() -> None:
    op.add_column(
        "doors",
        sa.Column(
            "scaling",
            JSONB(),
            nullable=True,
            comment="How an expandable or tileable door grows, with its example. Its own measurement columns are null.",
        ),
    )
    connection = op.get_bind()
    connection.execute(
        sa.text(
            """
            CREATE TEMPORARY TABLE scaling_doors ON COMMIT DROP AS
            SELECT * FROM (
                SELECT d.build_id, d.parameterization,
                    bool_or(t.stable_key = ANY(:expandable)) IS TRUE AS expandable,
                    bool_or(t.stable_key = ANY(:tileable)) IS TRUE AS tileable
                FROM public.doors d
                LEFT JOIN public.build_tag_assignments a ON a.build_id = d.build_id
                LEFT JOIN public.tag_definitions t ON t.id = a.tag_id
                GROUP BY d.build_id
            ) doors
            WHERE expandable OR tileable OR parameterization IS NOT NULL
            """
        ),
        {"expandable": list(_EXPANDABLE), "tileable": list(_TILEABLE)},
    )
    undecided = connection.scalars(
        sa.text(
            "SELECT build_id FROM scaling_doors WHERE tileable AND (expandable OR parameterization IS NOT NULL) "
            "ORDER BY build_id"
        )
    ).all()
    if undecided:
        msg = f"Decide first whether these doors are expandable or tileable: {undecided}"
        raise RuntimeError(msg)
    timings = ", ".join(
        f"'{name}', e.{column}, '{name}_approximate', e.{column}_approximate" for name, column in _TIMINGS.items()
    )
    with _build_edit("separate_scaling_doors"):
        op.execute(
            f"""
            UPDATE public.doors d SET scaling = jsonb_build_object(
                'schema_version', 1,
                'kind', CASE WHEN s.tileable THEN 'tileable' ELSE 'expandable' END,
                CASE WHEN s.tileable THEN 'tile' ELSE 'formulas' END, d.parameterization,
                'example', jsonb_build_object(
                    'door_dimensions', jsonb_build_array(e.door_width, e.door_height, e.door_depth),
                    {timings},
                    'size', jsonb_build_object(
                        'dimensions', jsonb_build_array(b.width, b.height, b.depth),
                        'dimensions_approximate', b.dimensions_approximate,
                        'reported_volume', b.reported_volume,
                        'reported_volume_approximate', b.reported_volume_approximate
                    )
                )
            )
            FROM scaling_doors s
            JOIN public.entrances e ON e.build_id = s.build_id
            JOIN public.builds b ON b.id = s.build_id
            WHERE d.build_id = s.build_id
            """
        )
        cleared = ", ".join(f"{column} = NULL, {column}_approximate = false" for column in _TIMINGS.values())
        op.execute(
            f"UPDATE public.entrances SET door_width = NULL, door_height = NULL, door_depth = NULL, {cleared} "
            "WHERE build_id IN (SELECT build_id FROM scaling_doors)"
        )
        op.execute(
            "UPDATE public.builds SET width = NULL, height = NULL, depth = NULL, dimensions_approximate = false, "
            "reported_volume = NULL, reported_volume_approximate = false "
            "WHERE id IN (SELECT build_id FROM scaling_doors)"
        )
        # Finish against the new snapshot: it reads the same facts, so no door gets a history entry.
        _replace_snapshot((_SQL / "build_history_snapshot_with_scaling.sql").read_text(encoding="utf-8"))
    op.drop_constraint("doors_parameterization_version_check", "doors", type_="check")
    op.drop_column("doors", "parameterization")
    op.create_check_constraint(
        "doors_scaling_check",
        "doors",
        "scaling IS NULL OR (scaling->'schema_version' = '1'::jsonb "
        "AND scaling->>'kind' IN ('expandable', 'tileable')) IS TRUE",
    )
    for column in ("answers", "edit_source"):
        path = "{door_form}" if column == "answers" else "{answers,door_form}"
        answers = column if column == "answers" else "(edit_source -> 'answers')"
        form = _FORM.format(answers=answers)
        # A new draft that hasn't said keeps the question open.
        op.execute(
            f"UPDATE public.submission_drafts SET {column} = jsonb_set({column}, '{path}', to_jsonb({form})) "
            f"WHERE category = 'door' AND jsonb_typeof({answers}) = 'object' "
            f"AND (edit_source IS NOT NULL OR {form} <> 'fixed')"
        )
    _move_form(29, 30)


def downgrade() -> None:
    """Restore each example as the door's own measurements. Tiles have nowhere to go and are dropped."""
    op.add_column("doors", sa.Column("parameterization", JSONB(), nullable=True))
    with _build_edit("merge_scaling_doors"):
        timings = ", ".join(
            f"{column} = (d.scaling -> 'example' ->> '{name}')::bigint, "
            f"{column}_approximate = (d.scaling -> 'example' ->> '{name}_approximate')::boolean"
            for name, column in _TIMINGS.items()
        )
        op.execute(
            f"""
            UPDATE public.entrances e SET
                door_width = (d.scaling #>> '{{example,door_dimensions,0}}')::integer,
                door_height = (d.scaling #>> '{{example,door_dimensions,1}}')::integer,
                door_depth = (d.scaling #>> '{{example,door_dimensions,2}}')::integer,
                {timings}
            FROM public.doors d WHERE d.build_id = e.build_id AND d.scaling IS NOT NULL
            """
        )
        op.execute(
            """
            UPDATE public.builds b SET
                width = (d.scaling #>> '{example,size,dimensions,0}')::integer,
                height = (d.scaling #>> '{example,size,dimensions,1}')::integer,
                depth = (d.scaling #>> '{example,size,dimensions,2}')::integer,
                dimensions_approximate = (d.scaling #>> '{example,size,dimensions_approximate}')::boolean,
                reported_volume = (d.scaling #>> '{example,size,reported_volume}')::bigint,
                reported_volume_approximate = (d.scaling #>> '{example,size,reported_volume_approximate}')::boolean
            FROM public.doors d WHERE d.build_id = b.id AND d.scaling IS NOT NULL
            """
        )
        op.execute(
            "UPDATE public.doors SET parameterization = NULLIF(scaling -> 'formulas', 'null'::jsonb) "
            "WHERE scaling IS NOT NULL"
        )
        _replace_snapshot((_SQL / "build_history_snapshot_with_unresolved_tags.sql").read_text(encoding="utf-8"))
    op.drop_constraint("doors_scaling_check", "doors", type_="check")
    op.drop_column("doors", "scaling")
    op.create_check_constraint(
        "doors_parameterization_version_check",
        "doors",
        "parameterization IS NULL OR (jsonb_typeof(parameterization) = 'object' "
        "AND parameterization->'schema_version' = '1'::jsonb) IS TRUE",
    )
    op.execute("UPDATE public.submission_drafts SET answers = answers - 'door_form' WHERE category = 'door'")
    op.execute(
        "UPDATE public.submission_drafts SET edit_source = edit_source #- '{answers,door_form}' "
        "WHERE category = 'door' AND edit_source IS NOT NULL"
    )
    _move_form(30, 29)


@contextmanager
def _build_edit(source: str) -> Iterator[None]:
    """Allow build changes, then finish their history before the tables can be altered."""
    # An earlier migration in this transaction may have edited builds too, and left its constraints immediate.
    op.execute("SET CONSTRAINTS ALL DEFERRED")
    op.execute(_CLEAR_BUILD_EDIT)
    op.get_bind().execute(
        sa.text(
            "SELECT public.begin_build_edit(jsonb_build_object('operation', 'edit', 'source', CAST(:source AS text), "
            "'actor_system', 'data_migration', 'operation_id', gen_random_uuid()))"
        ),
        {"source": source},
    )
    yield
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
    op.execute("SELECT public.close_build_edit()")
    op.execute(_CLEAR_BUILD_EDIT)


def _replace_snapshot(sql: str) -> None:
    definition = sql.replace(_SNAPSHOT, _SNAPSHOT.replace("CREATE", "CREATE OR REPLACE"))
    op.get_bind().exec_driver_sql(definition.replace("%", "%%"))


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
