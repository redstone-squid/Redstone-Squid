"""Preview or apply reviewed description cleanup through build history."""

import argparse
import asyncio
import json
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from squid.core.builds.domain.credits import Credit, CreditedName
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.timing import TimingConvention

_TIMINGS = frozenset(
    {
        "opening_time",
        "closing_time",
        "opening_visible_time",
        "closing_visible_time",
        "opening_reset_time",
        "closing_reset_time",
    }
)
_TIMING_FIELDS = _TIMINGS | {f"{name}_approximate" for name in _TIMINGS}


class CreditRoleEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    old_display_role: str | None
    display_role: str

    @model_validator(mode="after")
    def validate_role(self) -> CreditRoleEdit:
        role = Credit(who=CreditedName(self.name), display_role=self.display_role).display_role
        assert role is not None
        self.display_role = role
        if self.display_role == self.old_display_role:
            msg = "A credit display role must change."
            raise ValueError(msg)
        return self


class CleanupEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: int = Field(gt=0)
    revision: int = Field(gt=0)
    old_description: str
    description: str | None
    old_timings: dict[str, int | bool | None] = Field(default_factory=dict)
    changes: dict[str, int | bool] = Field(default_factory=dict)
    timing_convention: TimingConvention | None = None
    old_parameterization: dict | None = None
    parameterization: dict | None = None
    credits: list[CreditRoleEdit] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_changes(self) -> CleanupEdit:
        if self.changes.keys() != self.old_timings.keys() or self.changes.keys() - _TIMING_FIELDS:
            msg = "Give the previous value for each supported timing field being changed."
            raise ValueError(msg)
        for field, value in self.changes.items():
            old = self.old_timings[field]
            if field in _TIMINGS:
                # Legacy reset values can be negative. Fill missing measurements only.
                valid = type(value) is int and old is None and (value >= 0 or field.endswith("_reset_time"))
            else:
                valid = value is True and old is False
            if not valid:
                msg = f"Timing change would replace existing data or has the wrong type: {field}."
                raise ValueError(msg)
        if self.parameterization is not None:
            DoorParameterization.model_validate(self.parameterization)
        elif self.old_parameterization is not None:
            msg = "This cleanup only fills or repairs expansion documents."
            raise ValueError(msg)
        if len({credit.id for credit in self.credits}) != len(self.credits):
            msg = "Each credit can appear only once."
            raise ValueError(msg)
        if not (
            self.description != self.old_description
            or self.changes
            or self.timing_convention is not None
            or self.parameterization != self.old_parameterization
            or self.credits
        ):
            msg = "Each reviewed build must have a change."
            raise ValueError(msg)
        return self


_PLAN = TypeAdapter(list[CleanupEdit])


async def apply_cleanup(path: Path, execute: bool) -> None:
    edits = sorted(_PLAN.validate_json(path.read_bytes()), key=lambda edit: edit.id)
    ids = {edit.id for edit in edits}
    if not edits or len(ids) != len(edits):
        msg = "Supply a nonempty plan with one entry per build."
        raise SystemExit(msg)

    connection = await asyncpg.connect(timeout=5, command_timeout=60)
    operation_id = uuid4()
    try:
        async with connection.transaction(readonly=not execute):
            await connection.execute("SET LOCAL lock_timeout = '5s'")
            lock = " FOR UPDATE" if execute else ""
            builds = {
                row["id"]: row
                for row in await connection.fetch(
                    """
                    SELECT id, revision, description, timing_convention
                    FROM public.builds
                    WHERE id = ANY($1::bigint[]) AND submission_status = 1 AND lock_token IS NULL
                    ORDER BY id
                    """
                    + lock,
                    sorted(ids),
                )
            }
            for edit in edits:
                build = builds.get(edit.id)
                if build is None or build["revision"] != edit.revision or build["description"] != edit.old_description:
                    msg = f"Build {edit.id} is unavailable, locked, or differs from its reviewed revision."
                    raise SystemExit(msg)
                if edit.timing_convention is not None and build["timing_convention"] is not None:
                    msg = f"Build {edit.id} already has a timing convention."
                    raise SystemExit(msg)
                if edit.changes or edit.timing_convention is not None:
                    entrance = await connection.fetchrow("SELECT * FROM public.entrances WHERE build_id = $1", edit.id)
                    if entrance is None or any(
                        entrance[field] != expected for field, expected in edit.old_timings.items()
                    ):
                        msg = f"Build {edit.id} has different stored timings."
                        raise SystemExit(msg)
                if edit.parameterization != edit.old_parameterization:
                    door = await connection.fetchrow(
                        "SELECT scaling -> 'formulas' AS formulas, scaling ->> 'kind' AS kind FROM public.doors WHERE build_id = $1",
                        edit.id,
                    )
                    if (
                        door is None
                        or door["kind"] != "expandable"
                        or json.loads(door["formulas"] or "null") != edit.old_parameterization
                    ):
                        msg = f"Build {edit.id} isn't expandable or has a different stored expansion."
                        raise SystemExit(msg)
                if edit.credits:
                    credits = await connection.fetch(
                        "SELECT id, name, display_role FROM public.build_credits WHERE build_id = $1", edit.id
                    )
                    existing = {row["id"]: (row["name"], row["display_role"]) for row in credits}
                    if any(
                        existing.get(credit.id) != (credit.name, credit.old_display_role) for credit in edit.credits
                    ):
                        msg = f"Build {edit.id} has different stored credits."
                        raise SystemExit(msg)

            if not execute:
                print(f"Preview verified {len(edits)} approved builds.")
                return

            await connection.execute(
                """
                SELECT public.begin_build_edit(jsonb_build_object(
                    'operation', 'edit', 'source', 'reviewed_description_cleanup',
                    'actor_system', 'data_migration', 'operation_id', $1::uuid,
                    'comment', 'Move verified description details into the build fields.'
                ))
                """,
                operation_id,
            )
            for edit in edits:
                if edit.description != edit.old_description or edit.timing_convention is not None:
                    await connection.execute(
                        """
                        UPDATE public.builds SET description = $2, timing_convention = coalesce($3, timing_convention)
                        WHERE id = $1
                        """,
                        edit.id,
                        edit.description,
                        edit.timing_convention,
                    )
                if edit.changes:
                    assignments = ", ".join(f"{field} = ${index}" for index, field in enumerate(edit.changes, 2))
                    await connection.execute(
                        f"UPDATE public.entrances SET {assignments} WHERE build_id = $1",
                        edit.id,
                        *edit.changes.values(),
                    )
                if edit.parameterization != edit.old_parameterization:
                    await connection.execute(
                        "UPDATE public.doors SET scaling = jsonb_set(scaling, '{formulas}', $2::jsonb) WHERE build_id = $1",
                        edit.id,
                        json.dumps(edit.parameterization),
                    )
                for credit in edit.credits:
                    await connection.execute(
                        "UPDATE public.build_credits SET display_role = $2 WHERE id = $1",
                        credit.id,
                        credit.display_role,
                    )
            await connection.execute("SELECT public.close_build_edit()")
            await connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
            revisions = dict(
                await connection.fetch(
                    """
                    SELECT b.id, b.revision
                    FROM public.build_edit_history h JOIN public.builds b ON b.id = h.build_id
                    WHERE h.operation_id = $1
                    """,
                    operation_id,
                )
            )
            if revisions != {edit.id: edit.revision + 1 for edit in edits}:
                msg = "Build history does not match the reviewed edits."
                raise RuntimeError(msg)
        print(f"Committed and verified {len(edits)} build edits under {operation_id}.")
    finally:
        await connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="Reviewed JSON plan. Uses the PostgreSQL environment.")
    parser.add_argument("--execute", action="store_true", help="Apply the entire reviewed plan in one transaction.")
    arguments = parser.parse_args()
    asyncio.run(apply_cleanup(arguments.plan, arguments.execute))
