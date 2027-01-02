"""Revision-checked moderation changes to a build's category."""

from dataclasses import replace
from typing import Protocol, Self

from pydantic import BaseModel, ConfigDict, model_validator
from pydantic_core import PydanticCustomError

from squid.core.builds.application.edit_schema import DoorChanges, ExtenderChanges, FlyingMachineChanges
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import PreparedBuildEdit
from squid.core.builds.application.ports import BuildUnitOfWork
from squid.core.builds.application.services import BuildService, category_issues
from squid.core.builds.domain import BuildSpec, FlyingMachineSpec
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.errors import BuildEditValidationError, BuildNotFoundError
from squid.core.builds.models import Build
from squid.core.edits.application import EditUnitOfWork
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, PreparedEdit, Revision, require_revision
from squid.core.errors import ValidationError
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_RECLASSIFY

_INVALID_VALUE = "value_error"
BUILD_CATEGORY_EDIT = "build.category"


class BuildCategoryChange(BaseModel):
    """The destination and any known facts particular to that category."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    category: BuildKind
    door: DoorChanges | None = None
    extender: ExtenderChanges | None = None
    flying_machine: FlyingMachineChanges | None = None

    @model_validator(mode="after")
    def validate_details(self) -> Self:
        if self.door is not None and self.category is not BuildKind.DOOR:
            msg = "Door details must match the selected category."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        if self.extender is not None and self.category is not BuildKind.EXTENDER:
            msg = "Extender details must match the selected category."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        if self.flying_machine is not None and self.category is not BuildKind.FLYING_MACHINE:
            msg = "Flying machine details must match the selected category."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self

    def spec(self, current: Build) -> BuildSpec:
        """The shared facts of `current` with the supplied ones for the new category. Unknown facts stay empty."""
        spec = current.spec().with_category(self.category)
        changes = self.door if self.door is not None else self.extender
        if self.flying_machine is not None:
            return replace(spec, details=FlyingMachineSpec(modes=tuple(self.flying_machine.modes)))
        if changes is None:
            return spec
        assert spec.details is not None
        return replace(
            spec, details=replace(spec.details, **{name: getattr(changes, name) for name in changes.model_fields_set})
        )


class BuildCategoryUnitOfWork(BuildUnitOfWork, EditUnitOfWork, Protocol):
    pass


class BuildCategoryEdit:
    """Move a build to another category, preserving its identity and shared facts.

    Its tags are resolved again for the new category, so a new door or extender without a pattern
    becomes Regular and tags that do not apply there become unofficial names.
    """

    def __init__(self, builds: BuildService, permissions: PermissionService) -> None:
        self._builds = builds
        self._permissions = permissions

    async def prepare(self, uow: BuildCategoryUnitOfWork, command: EditCommand) -> PreparedBuildEdit:
        actor = uow.context.effective
        if command.purpose != "edit" or len(command.expected) != 1 or command.expected[0].target.kind != "build":
            raise ValidationError
        actor.require_account_id()
        await self._permissions.require(actor, BUILD_SUBMISSION_RECLASSIFY, uow=uow)
        expected = command.expected[0]
        build_id = int(expected.target.key)
        current = await uow.builds.get_for_update(build_id)
        if current is None:
            raise BuildNotFoundError(build_id)
        revision = require_revision(expected, current.revision)
        change = BuildCategoryChange.model_validate(command.values.unpack())
        if current.category is change.category:
            msg = "Choose a different category."
            raise ValidationError(msg)
        # Stage a detached copy, since resolving tags on the locked build could flush them early.
        build = await self._builds.get(build_id)
        if build is None:
            raise BuildNotFoundError(build_id)
        build = await self._builds.stage(build, replace(BuildState.of(build), spec=change.spec(build)))
        if problems := category_issues(build):
            raise BuildEditValidationError(problems)
        await self._builds.require_schematic(uow, build)
        # A category change is recorded in database history but cannot be
        # replayed by the generic editor's undo button.
        return PreparedBuildEdit(
            EditValues.of({"category": current.category.value}),
            EditValues.of({"category": build.category.value}).patch(BuildState.of(build).values()),
            final=True,
            revisions=(revision,),
            build=build,
        )

    async def apply(
        self, uow: BuildCategoryUnitOfWork, command: EditCommand, prepared: PreparedEdit
    ) -> tuple[Revision, ...]:
        actor = uow.context.effective
        assert isinstance(prepared, PreparedBuildEdit)
        async with uow.builds.editing(
            actor=actor.require_account_id(),
            source="build_category_change",
            operation="moderation",
            correlation_kind="edit_operation",
            correlation_id=str(command.operation_id),
        ):
            await self._builds.write_edit(uow, prepared.build, actor.require_account_id())
        await uow.conversations.record_edit(prepared.build, actor.require_account_id())
        return (Revision(EditTarget.build(prepared.build.id), prepared.build.revision),)
