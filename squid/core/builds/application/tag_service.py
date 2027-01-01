"""Read and validate official build tags in short database scopes."""

import re
from collections.abc import Sequence
from functools import partial
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from squid.core.builds.application.tags import TagResolution
from squid.core.builds.domain import RestrictionTypeLiteral, normalize_tag_name
from squid.core.builds.domain.models import BuildKind
from squid.core.concurrency import run_all
from squid.core.tags.models import TagDefinition
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


class _InferenceVocabularyJson(BaseModel):
    """Approved tag names supplied to the build inference prompt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    component: tuple[str, ...]
    wiring_placement: tuple[str, ...] = Field(alias="wiring-placement")
    animated: tuple[str, ...]
    miscellaneous: tuple[str, ...]
    patterns: tuple[str, ...]


class BuildTagRepository(Protocol):
    async def get_valid_restrictions(self, type: RestrictionTypeLiteral) -> Sequence[str]: ...
    async def get_valid_door_types(self) -> Sequence[str]: ...
    async def resolve_tags(
        self, *, build_kind: str | None, restrictions: Sequence[str], patterns: Sequence[str]
    ) -> TagResolution: ...
    async def showcase_definitions(self, keys: Sequence[str]) -> Sequence[TagDefinition]: ...


class BuildTagService:
    """Resolve official names and validate inference inputs."""

    def __init__(self, *, uow_factory: UnitOfWorkFactory[TagUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def get_valid_restrictions(self, type: RestrictionTypeLiteral) -> Sequence[str]:
        async with self._uow_factory() as uow:
            return await uow.build_tags.get_valid_restrictions(type)

    async def get_valid_door_types(self) -> Sequence[str]:
        async with self._uow_factory() as uow:
            return await uow.build_tags.get_valid_door_types()

    async def inference_vocabulary(self) -> str:
        """Return the current approved names, grouped by the inference fields."""
        types: tuple[RestrictionTypeLiteral, ...] = ("component", "wiring-placement", "animated", "miscellaneous")
        results = await run_all(
            [
                *(partial(self.get_valid_restrictions, kind) for kind in types),
                self.get_valid_door_types,
            ]
        )
        return _InferenceVocabularyJson.model_validate(
            dict(zip((*types, "patterns"), results, strict=True))
        ).model_dump_json(by_alias=True)

    async def resolve_tags(
        self, *, build_kind: str | None, restrictions: Sequence[str], patterns: Sequence[str]
    ) -> TagResolution:
        async with self._uow_factory() as uow:
            return await uow.build_tags.resolve_tags(
                build_kind=build_kind, restrictions=restrictions, patterns=patterns
            )

    async def showcase_definitions(self, keys: Sequence[str]) -> Sequence[TagDefinition]:
        if not keys:
            return ()
        async with self._uow_factory() as uow:
            return await uow.build_tags.showcase_definitions(keys)

    async def validate_restrictions(
        self, restrictions: list[str], type: RestrictionTypeLiteral, kind: BuildKind | None = None
    ) -> tuple[list[str], list[str]]:
        """Resolve approved names and aliases, retaining unknown or ambiguous input.

        A name can mean different tags on different kinds of build, so pass `kind` if it is known.
        """
        expanded: list[str] = []
        for value in restrictions:
            if re.fullmatch(r"(?:non|not)[ -]*loc(?:ational)?\s*/\s*dir(?:ectional)?", value.strip(), re.IGNORECASE):
                # This common source abbreviation applies the negation to both constraints.
                expanded.extend(("Not Locational", "Not Directional"))
            else:
                expanded.append(value)
        restrictions = expanded
        resolution = await self.resolve_tags(build_kind=kind, restrictions=restrictions, patterns=())
        return _validated_names(
            restrictions,
            [item.definition for item in resolution.assignments if item.definition.restriction_type == type],
            resolution.unknown_restrictions,
        )

    async def validate_door_types(self, door_types: list[str]) -> tuple[list[str], list[str]]:
        """Split door pattern names into recognized display names and unrecognized input."""
        resolution = await self.resolve_tags(build_kind=BuildKind.DOOR, restrictions=(), patterns=door_types)
        return _validated_names(
            door_types, [item.definition for item in resolution.assignments], resolution.unknown_patterns
        )


def _validated_names(
    requested: list[str], definitions: list[TagDefinition], unresolved: frozenset[str]
) -> tuple[list[str], list[str]]:
    by_name = {
        name: definition.display_name
        for definition in definitions
        for name in {definition.normalized_name, *(alias.normalized_alias for alias in definition.aliases)}
    }
    recognized: list[str] = []
    unknown: list[str] = []
    for value in requested:
        name = normalize_tag_name(value)
        if name in unresolved or name not in by_name:
            unknown.append(value)
        elif by_name[name] not in recognized:
            recognized.append(by_name[name])
    return recognized, unknown


class TagUnitOfWork(UnitOfWork, Protocol):
    @property
    def build_tags(self) -> BuildTagRepository: ...
