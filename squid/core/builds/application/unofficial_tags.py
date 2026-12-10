"""Map an unofficial tag name onto an official tag across every build that holds it.

Builds keep restriction, pattern and showcase names that match no official tag (see
`UnresolvedTags`). Once staff decide such a name means an existing tag, mapping edits each build
that holds it: the name leaves the build's unofficial names and the official tag joins its tags.
Each build changes through an ordinary build edit, so it gets a history entry and its own
revision; one build that cannot take the tag, such as an edition conflict, does not stop the
rest. Mapping a restriction also adds the name as an alias, so later submissions resolve it.
"""

from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Literal, Protocol

from squid.core.actors import Actor
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import BUILD_EDIT, build_target
from squid.core.builds.application.queries import BuildReader
from squid.core.builds.domain import ShowcaseTag
from squid.core.builds.domain.tags import normalize_tag_name
from squid.core.builds.errors import AliasAlreadyAddedError
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditCommand, EditValues, LatestRevision, Revision
from squid.core.errors import ConflictError, ValidationError
from squid.core.i18n import tr
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import TAG_PROPOSAL_APPROVE
from squid.core.tags.application.edits import ALIAS_EDIT, AliasValues, tag_target
from squid.core.tags.domain import TagAuthority, TagSemanticKind
from squid.core.tags.models import TagDefinition
from squid.core.unit_of_work import ReadUnitOfWork, UnitOfWorkFactory

type UnofficialKind = Literal["restriction", "pattern", "showcase"]

_KINDS: dict[UnofficialKind, TagSemanticKind] = {
    "restriction": TagSemanticKind.RESTRICTION,
    "pattern": TagSemanticKind.PATTERN,
    "showcase": TagSemanticKind.SHOWCASE,
}


@dataclass(frozen=True, slots=True)
class UnofficialName:
    """One unofficial name, in its most common spelling, and how many builds hold it."""

    kind: UnofficialKind
    name: str
    builds: int


@dataclass(frozen=True, slots=True)
class MappingResult:
    """The builds that now hold the official tag, and the ones that could not take it."""

    mapped: tuple[int, ...]
    failed: tuple[int, ...]


class UnofficialTagQueries(Protocol):
    async def unofficial_names(self, *, limit: int) -> Sequence[UnofficialName]:
        """The most widely held unofficial names, most builds first."""
        ...

    async def unofficial_holders(self, kind: UnofficialKind, name: str) -> Sequence[int]:
        """IDs of builds holding `name` as an unofficial name of `kind`, matched normalized."""
        ...

    async def approved_tag(self, stable_key: str) -> TagDefinition | None: ...


class UnofficialTagUnitOfWork(ReadUnitOfWork, Protocol):
    @property
    def build_queries(self) -> UnofficialTagQueries: ...

    @property
    def builds(self) -> BuildReader: ...


class UnofficialTagMapping:
    """List unofficial names and map one onto an official tag. Staff only."""

    def __init__(
        self,
        factory: UnitOfWorkFactory[UnofficialTagUnitOfWork],
        edits: EditRunner,
        permissions: PermissionService,
        *,
        actor: Actor,
    ) -> None:
        self._factory = factory
        self._edits = edits
        self._permissions = permissions
        self._actor = actor

    async def names(self, *, limit: int = 100) -> Sequence[UnofficialName]:
        await self._permissions.require(self._actor, TAG_PROPOSAL_APPROVE)
        async with self._factory() as uow:
            return await uow.build_queries.unofficial_names(limit=limit)

    async def map(self, kind: UnofficialKind, name: str, tag_key: str) -> MappingResult:
        """Give every build holding `name` the official tag `tag_key` in its place.

        Raises:
            ValidationError: `tag_key` names no approved official tag of `kind`.
        """
        await self._permissions.require(self._actor, TAG_PROPOSAL_APPROVE)
        async with self._factory() as uow:
            tag = await uow.build_queries.approved_tag(tag_key)
            holders = await uow.build_queries.unofficial_holders(kind, name)
        if (
            tag is None
            or tag.semantic_kind is not _KINDS[kind]
            or (kind != "showcase" and tag.authority is not TagAuthority.OFFICIAL)
        ):
            raise ValidationError(tr(t"builds-unofficial-tag-invalid = Choose an approved tag of the same kind."))
        if kind == "restriction":
            alias = AliasValues(alias=name).edit_values()
            # The alias may already exist, or belong to another restriction; the builds still map.
            with suppress(AliasAlreadyAddedError, ValidationError):
                await self._edits.execute(EditCommand(ALIAS_EDIT, (Revision(tag_target(tag.id), tag.revision),), alias))
        mapped: list[int] = []
        failed: list[int] = []
        for build_id in holders:
            try:
                await self._map_build(build_id, kind, name, tag)
            except ConflictError, ValidationError:
                failed.append(build_id)
            else:
                mapped.append(build_id)
        return MappingResult(tuple(mapped), tuple(failed))

    async def _map_build(self, build_id: int, kind: UnofficialKind, name: str, tag: TagDefinition) -> None:
        async with self._factory() as uow:
            build = await uow.builds.get(build_id)
        if build is None:
            return
        state = BuildState.of(build)
        changes = state.diff(mapped_state(state, kind, name, tag))
        if not changes:
            return
        # Edit comments are stored text, like the ones people write, so this one is not localized.
        changes["comment"] = f"Mapped the unofficial name {name!r} to {tag.display_name}."
        command = EditCommand(BUILD_EDIT, (LatestRevision(build_target(build_id)),), EditValues.of(changes))
        await self._edits.execute(command)


def mapped_state(state: BuildState, kind: UnofficialKind, name: str, tag: TagDefinition) -> BuildState:
    """`state` with the unofficial `name` replaced by the official `tag`."""
    key = normalize_tag_name(name)
    spec = state.spec
    unresolved = spec.unresolved
    match kind:
        case "restriction":
            # Saving files a resolved restriction under its tag's own restriction list.
            spec = replace(
                spec,
                miscellaneous_restrictions=(*spec.miscellaneous_restrictions, tag.display_name),
                unresolved=replace(
                    unresolved,
                    restrictions=tuple(item for item in unresolved.restrictions if normalize_tag_name(item[1]) != key),
                ),
            )
        case "pattern":
            spec = replace(
                spec,
                patterns=(*spec.patterns, tag.display_name),
                unresolved=replace(
                    unresolved, patterns=tuple(item for item in unresolved.patterns if normalize_tag_name(item) != key)
                ),
            )
        case "showcase":
            spec = replace(
                spec,
                unresolved=replace(
                    unresolved, showcase=tuple(item for item in unresolved.showcase if normalize_tag_name(item) != key)
                ),
            )
            if all(existing.key != tag.stable_key for existing in state.showcase_tags):
                state = replace(state, showcase_tags=(*state.showcase_tags, ShowcaseTag(tag.stable_key)))
    return replace(state, spec=spec)


__all__ = ["MappingResult", "UnofficialName", "UnofficialTagMapping", "mapped_state"]
