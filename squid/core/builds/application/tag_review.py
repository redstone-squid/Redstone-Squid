"""Review the tag names builds hold that match no tag, and the showcase tags members propose.

Builds keep restriction, pattern and showcase names that match no tag (see `UnresolvedTags`).
Members propose showcase tags either by typing a new name on a build or as a standalone proposal,
so one showcase name can be both, and the review lists it once. Staff decide each name:

- Approve, for a showcase name: publish the proposed tag, creating it if only builds name it.
- Map: give every build holding the name an approved tag of the same kind in its place.
- Drop: take the name off every build holding it.

Each build changes through an ordinary build edit, so it gets a history entry and its own
revision; one build that cannot change, such as an edition conflict, does not stop the rest.
Mapping or dropping a showcase name rejects a pending proposal of that name.

The review history keeps one entry per decision. Changing a proposal's status records the decision
in the same transaction, and deciding a name adds the builds it changed to that entry.
"""

from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Literal, Protocol
from uuid import UUID, uuid4

from squid.core.actors import Actor
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import BUILD_EDIT
from squid.core.builds.application.queries import BuildReader
from squid.core.builds.application.tag_suggestions import TAG_KINDS, PostExcerpt, TagSuggestions
from squid.core.builds.domain import ShowcaseTag
from squid.core.builds.domain.community import CommunityTag, TagUse
from squid.core.builds.domain.tags import UnresolvedTagKind, normalize_tag_name
from squid.core.builds.errors import AliasAlreadyAddedError
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, Revision
from squid.core.errors import ConflictError, ValidationError
from squid.core.i18n import tr
from squid.core.pagination import Page, PageSelector, offset_page
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_ARCHIVE,
    TAG_PROPOSAL_LIST,
    TAG_PROPOSAL_REJECT,
)
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    AliasValues,
    ModerationValues,
    ProposalValues,
)
from squid.core.tags.application.services import TagProposal, TagService
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition, TagReviewAction
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


@dataclass(frozen=True, slots=True)
class UnofficialName:
    """One unofficial name, in its most common spelling, how many builds hold it, and a few of them."""

    kind: UnresolvedTagKind
    name: str
    builds: int
    examples: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class ReviewedName:
    """A name waiting on staff: held by `builds` builds, proposed as `proposal`, or both."""

    kind: UnresolvedTagKind
    name: str
    builds: int
    examples: tuple[int, ...]
    """Up to three build IDs holding the name, newest first."""
    proposal: TagProposal | None = None


@dataclass(frozen=True, slots=True)
class OneOffName:
    """A name only one build holds and nobody proposed, with what helps staff read it."""

    kind: UnresolvedTagKind
    name: str
    build_id: int
    suggestions: tuple[str, ...]
    """Keys of the tags it may mean, closest first. Often wrong, so staff choose."""
    excerpt: PostExcerpt | None
    """Where the build's post uses the name, or None when it doesn't."""


@dataclass(frozen=True, slots=True)
class MappingResult:
    """The builds that changed, and the ones that could not."""

    mapped: tuple[int, ...]
    failed: tuple[int, ...]


class UnofficialTagQueries(Protocol):
    async def unofficial_names(self) -> Sequence[UnofficialName]:
        """Every unofficial name, most builds first."""
        ...

    async def unofficial_holders(self, kind: UnresolvedTagKind, name: str) -> Sequence[int]:
        """IDs of builds holding `name` as an unofficial name of `kind`, matched normalized."""
        ...

    async def posts(self, build_ids: Sequence[int]) -> dict[int, str]:
        """The text of the Discord messages each build came from, for builds that have any."""
        ...

    async def approved_tag(self, stable_key: str) -> TagDefinition | None: ...


class CommunityRepository(Protocol):
    async def begin_name_review(self, review: TagReviewAction, proposals: Sequence[int]) -> int:
        """Record a decision about a name before its builds change, and return the entry's ID.

        `proposals` are the proposals the decision approved or rejected. Their entry becomes this one.
        """
        ...

    async def finish_name_review(self, review_id: int, mapped: Sequence[int], failed: Sequence[int]) -> None:
        """Add the builds a decision changed and replace the ones it could not."""
        ...

    async def community_for_update(self, tag_id: int, revision: int) -> TagDefinition: ...
    async def revise_community(self, tag: TagDefinition, change: CommunityTag) -> None: ...
    async def community_uses(self, tag_id: int) -> list[TagUse]: ...
    async def reassign_community(
        self, source: TagDefinition, actor: int, *, merge_into: int | None, choices: dict[int, list[int]]
    ) -> None:
        """Merge or split `source`, recording the decision."""
        ...


class TagReviewUnitOfWork(UnitOfWork, Protocol):
    @property
    def tags(self) -> CommunityRepository: ...

    @property
    def build_queries(self) -> UnofficialTagQueries: ...

    @property
    def builds(self) -> BuildReader: ...


class TagReview:
    """List names waiting on staff and decide them. Staff only."""

    def __init__(
        self,
        factory: UnitOfWorkFactory[TagReviewUnitOfWork],
        tags: TagService,
        edits: EditRunner,
        permissions: PermissionService,
        *,
        actor: Actor,
    ) -> None:
        self._factory = factory
        self._tags = tags
        self._edits = edits
        self._permissions = permissions
        self._actor = actor

    async def revise_community(self, tag_id: int, revision: int, change: CommunityTag) -> int:
        actor = self._actor.require_account_id()
        async with self._factory() as uow:
            tag = await uow.tags.community_for_update(tag_id, revision)
            if tag.created_by_account_id != actor or tag.display_name != change.name:
                await self._permissions.require(self._actor, TAG_PROPOSAL_APPROVE)
            await uow.tags.revise_community(tag, change)
            result = tag.revision
            await uow.commit()
            return result

    async def community_uses(self, tag_id: int) -> list[TagUse]:
        await self._permissions.require(self._actor, TAG_PROPOSAL_LIST)
        async with self._factory() as uow:
            return await uow.tags.community_uses(tag_id)

    async def reassign_community(
        self, tag_id: int, revision: int, *, merge_into: int | None, choices: dict[int, list[int]]
    ) -> int:
        await self._permissions.require(self._actor, TAG_PROPOSAL_ARCHIVE)
        async with self._factory() as uow:
            source = await uow.tags.community_for_update(tag_id, revision)
            await uow.tags.reassign_community(
                source, self._actor.require_account_id(), merge_into=merge_into, choices=choices
            )
            revision = source.revision
            await uow.commit()
            return revision

    async def page(self, selector: PageSelector, page_size: int) -> Page[ReviewedName]:
        """Page the names waiting on staff, most builds first, then proposals no build names yet.

        Leaves out the names `one_offs` lists.
        """
        names = await self.names()
        proposals = await self._tags.list_proposals(TagModerationStatus.PENDING)
        by_name = {
            normalize_tag_name(p.definition.display_name): p
            for p in proposals
            if p.definition.value_type == TagValueType.NONE
        }
        rows = [
            ReviewedName(
                name.kind,
                name.name,
                name.builds,
                name.examples,
                by_name.pop(normalize_tag_name(name.name), None) if name.kind == "showcase" else None,
            )
            for name in names
        ]
        rows = [row for row in rows if row.builds > 1 or row.proposal is not None]
        rows.extend(ReviewedName("showcase", p.definition.display_name, 0, (), p) for p in by_name.values())
        rows.extend(
            ReviewedName("showcase", p.definition.display_name, 0, (), p)
            for p in proposals
            if p.definition.value_type != TagValueType.NONE
        )
        return offset_page(rows, offset=selector.offset, page_size=page_size)

    async def one_offs(self, selector: PageSelector, page_size: int, *, suggested: bool | None) -> Page[OneOffName]:
        """Page the names only one build holds, newest build first.

        `suggested` keeps only the names with a suggested tag, or only those without one.
        """
        names = await self.names()
        pending = {
            normalize_tag_name(tag.display_name)
            for tag in await self._tags.pending()
            if tag.value_type == TagValueType.NONE
        }
        suggestions = TagSuggestions(await self._tags.public_definitions())
        rows = [
            (name, () if suggested is None else suggestions.best(name.kind, name.name))
            for name in names
            if name.builds == 1 and not (name.kind == "showcase" and normalize_tag_name(name.name) in pending)
        ]
        if suggested is not None:
            rows = [row for row in rows if bool(row[1]) == suggested]
        rows.sort(key=lambda row: (-row[0].examples[0], row[0].name.casefold()))
        page = offset_page(rows, offset=selector.offset, page_size=page_size)
        async with self._factory() as uow:
            posts = await uow.build_queries.posts([name.examples[0] for name, _ in page.items])
        return page.with_items(
            OneOffName(
                name.kind,
                name.name,
                name.examples[0],
                best or suggestions.best(name.kind, name.name),
                PostExcerpt.find(name.name, posts.get(name.examples[0], "")),
            )
            for name, best in page.items
        )

    async def names(self) -> Sequence[UnofficialName]:
        await self._permissions.require(self._actor, TAG_PROPOSAL_LIST)
        async with self._factory() as uow:
            return await uow.build_queries.unofficial_names()

    async def approve(self, name: str, proposal: Revision | None = None) -> MappingResult:
        """Publish the showcase tag `name` and give it to every build holding the name.

        `proposal` is the pending proposal of that name as the reviewer saw it. Without one, a
        tag of that name is created, unless one is already approved.

        Raises:
            ConflictError: `proposal` changed since the reviewer saw it.
        """
        await self._permissions.require(self._actor, TAG_PROPOSAL_APPROVE)
        if proposal is not None:
            return await self.approve_proposal(int(proposal.target.key), proposal.value)
        key = normalize_tag_name(name)
        approved = await self._tags.public_definitions(kind=TagSemanticKind.SHOWCASE)
        existing = next((tag for tag in approved if normalize_tag_name(tag.display_name) == key), None)
        if existing is not None:
            return await self.map("showcase", name, existing.stable_key)
        identity = await self._tags.reserve_identity()
        values = ProposalValues(display_name=name, value_type=TagValueType.NONE)
        result = await self._edits.execute(
            EditCommand(PROPOSAL_EDIT, (Revision(EditTarget.tag(identity), 0),), values.edit_values())
        )
        return await self.approve_proposal(identity, result.outcome.revisions[0].value)

    async def approve_proposal(self, tag_id: int, revision: int, operation_id: UUID | None = None) -> MappingResult:
        """Approve a pending proposal and give it to every build holding its name."""
        command = EditCommand(
            MODERATION_EDIT,
            (Revision(EditTarget.tag(tag_id), revision),),
            ModerationValues(status=TagModerationStatus.APPROVED).edit_values(),
            operation_id or uuid4(),
        )
        await self._edits.execute(command)
        tag = await self._tags.public_definition(tag_id)
        # A repeated request finds no public tag if it was archived in the meantime.
        if tag is None or tag.value_type != TagValueType.NONE:
            return MappingResult((), ())
        return await self._edit_holders(
            "showcase",
            tag.display_name,
            lambda state, name: mapped_state(state, "showcase", name, tag),
            tag.display_name,
            action="approved",
            proposals=(tag_id,),
        )

    async def map(self, kind: UnresolvedTagKind, name: str, tag_key: str) -> MappingResult:
        """Give every build holding `name` the approved tag `tag_key` in its place.

        Mapping a restriction also adds the name as an alias, so later submissions resolve it.

        Raises:
            ValidationError: `tag_key` names no approved tag of `kind`, or a user tag for a
                restriction or pattern.
        """
        await self._permissions.require(self._actor, TAG_PROPOSAL_APPROVE)
        async with self._factory() as uow:
            tag = await uow.build_queries.approved_tag(tag_key)
        if (
            tag is None
            or tag.semantic_kind is not TAG_KINDS[kind]
            or (kind == "showcase" and tag.value_type != TagValueType.NONE)
            or (kind != "showcase" and tag.authority is not TagAuthority.OFFICIAL)
        ):
            raise ValidationError(tr(t"builds-unofficial-tag-invalid = Choose an approved tag of the same kind."))
        if kind == "restriction":
            alias = AliasValues(alias=name).edit_values()
            # The alias may already exist, or belong to another restriction; the builds still map.
            with suppress(AliasAlreadyAddedError, ValidationError):
                await self._edits.execute(
                    EditCommand(ALIAS_EDIT, (Revision(EditTarget.tag(tag.id), tag.revision),), alias)
                )
        rejected = await self._reject_proposals(kind, name)
        return await self._edit_holders(
            kind,
            name,
            lambda state, held: mapped_state(state, kind, held, tag),
            tag.display_name,
            action="mapped",
            proposals=rejected,
        )

    async def drop(self, kind: UnresolvedTagKind, name: str) -> MappingResult:
        """Take `name` off every build holding it, and reject a pending proposal of that name."""
        await self._permissions.require(self._actor, TAG_PROPOSAL_REJECT)
        rejected = await self._reject_proposals(kind, name)
        return await self._edit_holders(
            kind,
            name,
            lambda state, held: without_name(state, kind, held),
            None,
            action="dropped",
            proposals=rejected,
        )

    async def _reject_proposals(self, kind: UnresolvedTagKind, name: str) -> list[int]:
        if kind != "showcase":
            return []
        key = normalize_tag_name(name)
        rejected: list[int] = []
        for tag in await self._tags.pending():
            if tag.value_type == TagValueType.NONE and normalize_tag_name(tag.display_name) == key:
                values = ModerationValues(status=TagModerationStatus.REJECTED).edit_values()
                await self._edits.execute(
                    EditCommand(MODERATION_EDIT, (Revision(EditTarget.tag(tag.id), tag.revision),), values)
                )
                rejected.append(tag.id)
        return rejected

    async def _edit_holders(
        self,
        kind: UnresolvedTagKind,
        name: str,
        change: Callable[[BuildState, str], BuildState],
        tag_name: str | None,
        *,
        action: Literal["approved", "mapped", "dropped"],
        proposals: Sequence[int],
    ) -> MappingResult:
        # Builds commit one by one, so record the decision first in case this stops partway.
        review = TagReviewAction(
            reviewer_id=self._actor.require_account_id(), kind=kind, name=name, action=action, target=tag_name
        )
        async with self._factory() as uow:
            review_id = await uow.tags.begin_name_review(review, proposals)
            holders = await uow.build_queries.unofficial_holders(kind, name)
            await uow.commit()
        # Edit comments are stored text, like the ones people write, so they are not localized.
        comment = (
            f"Removed the unofficial name {name!r}."
            if tag_name is None
            else f"Mapped the unofficial name {name!r} to {tag_name}."
        )
        mapped: list[int] = []
        failed: list[int] = []
        for build_id in holders:
            try:
                async with self._factory() as uow:
                    build = await uow.builds.get(build_id)
                if build is None:
                    continue
                state = BuildState.of(build)
                changes = state.diff(change(state, name))
                if not changes:
                    continue
                changes["comment"] = comment
                command = EditCommand(
                    BUILD_EDIT, (Revision(EditTarget.build(build_id), build.revision),), EditValues.of(changes)
                )
                await self._edits.execute(command)
            except ConflictError, ValidationError:
                failed.append(build_id)
            else:
                mapped.append(build_id)
        async with self._factory() as uow:
            await uow.tags.finish_name_review(review_id, mapped, failed)
            await uow.commit()
        return MappingResult(tuple(mapped), tuple(failed))


def without_name(state: BuildState, kind: UnresolvedTagKind, name: str) -> BuildState:
    """`state` without the unofficial `name` of `kind`."""
    key = normalize_tag_name(name)
    spec = state.spec
    unresolved = spec.unresolved
    match kind:
        case "restriction":
            restrictions = tuple(item for item in unresolved.restrictions if normalize_tag_name(item[1]) != key)
            unresolved = replace(unresolved, restrictions=restrictions)
        case "pattern":
            unresolved = replace(
                unresolved, patterns=tuple(item for item in unresolved.patterns if normalize_tag_name(item) != key)
            )
        case "showcase":
            unresolved = replace(
                unresolved, showcase=tuple(item for item in unresolved.showcase if normalize_tag_name(item) != key)
            )
    return replace(state, spec=replace(spec, unresolved=unresolved))


def mapped_state(state: BuildState, kind: UnresolvedTagKind, name: str, tag: TagDefinition) -> BuildState:
    """`state` with the unofficial `name` replaced by the official `tag`."""
    state = without_name(state, kind, name)
    spec = state.spec
    match kind:
        case "restriction":
            # Saving files a resolved restriction under its tag's own restriction list.
            spec = replace(spec, miscellaneous_restrictions=(*spec.miscellaneous_restrictions, tag.display_name))
        case "pattern":
            spec = replace(spec, patterns=(*spec.patterns, tag.display_name))
        case "showcase":
            if all(existing.key != tag.stable_key for existing in state.showcase_tags):
                state = replace(state, showcase_tags=(*state.showcase_tags, ShowcaseTag(tag.stable_key)))
    return replace(state, spec=spec)


__all__ = ["MappingResult", "OneOffName", "ReviewedName", "TagReview", "UnofficialName", "mapped_state", "without_name"]
