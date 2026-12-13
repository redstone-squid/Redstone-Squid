"""Propose, moderate, and assign user showcase tags."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from squid.core.builds.history import HistoryActor
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.pagination import ChronologicalSort, Page, PageSelector
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory

_QUERY_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(frozen=True, slots=True)
class TagProposal:
    """A showcase tag proposal and its proposer, or `None` when the proposing account is gone."""

    definition: TagDefinition
    proposer: HistoryActor | None


class TagDefinitionRepository(Protocol):
    """Persistence required by the tag moderation workflow."""

    async def create_showcase(
        self,
        *,
        stable_key: str,
        display_name: str,
        normalized_name: str,
        value_type: TagValueType,
        query_name: str | None,
        created_by_account_id: int,
    ) -> TagDefinition: ...

    async def reserve_identity(self) -> int: ...

    async def proposals(self, status: TagModerationStatus) -> Sequence[TagProposal]: ...

    async def get(self, tag_id: int | str) -> TagDefinition | None: ...

    async def approved(
        self,
        *,
        kind: TagSemanticKind | None = None,
        authority: TagAuthority | None = None,
        q: str = "",
        keys: set[str] | None = None,
    ) -> Sequence[TagDefinition]: ...

    async def set_status(self, tag_id: int, status: TagModerationStatus) -> TagDefinition | None: ...


class TagUnitOfWork(UnitOfWork, Protocol):
    @property
    def tags(self) -> TagDefinitionRepository: ...


class TagService:
    """Read published definitions and pending proposals for tag workspaces."""

    def __init__(self, *, uow_factory: UnitOfWorkFactory[TagUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def reserve_identity(self) -> int:
        async with self._uow_factory() as uow:
            return await uow.tags.reserve_identity()

    async def pending(self) -> Sequence[TagDefinition]:
        """List user definitions awaiting staff review."""
        proposals = await self.list_proposals(TagModerationStatus.PENDING)
        return tuple(proposal.definition for proposal in proposals)

    async def list_proposals(self, status: TagModerationStatus) -> Sequence[TagProposal]:
        """List showcase proposals in one moderation state, oldest first."""
        async with self._uow_factory() as uow:
            return await uow.tags.proposals(status)

    async def proposal_page(
        self, status: TagModerationStatus, *, sort: ChronologicalSort, selector: PageSelector, page_size: int
    ) -> Page[TagProposal]:
        rows = await self.list_proposals(status)
        return sort.page(
            rows,
            selector=selector,
            page_size=page_size,
            identifier=lambda row: row.definition.id,
            created_at=lambda row: row.definition.created_at,
        )

    async def public_definitions(
        self,
        *,
        kind: TagSemanticKind | None = None,
        authority: TagAuthority | None = None,
        q: str = "",
        include_families: bool = False,
    ) -> Sequence[TagDefinition]:
        """List tag definitions available to public search and build clients."""
        async with self._uow_factory() as uow:
            matches = await uow.tags.approved(kind=kind, authority=authority, q=q)
            if not q or not include_families:
                return matches
            families = {
                tag.family.key
                for row in matches
                if row.authority is TagAuthority.OFFICIAL and (tag := OFFICIAL_TAGS.get(row.stable_key)) and tag.family
            }
            if not families:
                return matches
            keys = {row.stable_key for row in matches}
            keys.update(tag.key for tag in OFFICIAL_TAGS if tag.family and tag.family.key in families)
            return await uow.tags.approved(kind=kind, authority=authority, keys=keys)

    async def restriction_family(self, definition: TagDefinition) -> tuple[list[TagDefinition], list[int]]:
        """Published tiers in rules order and the ones implied by this restriction."""
        official = OFFICIAL_TAGS.get(definition.stable_key)
        if definition.authority is not TagAuthority.OFFICIAL or not official or not official.family:
            return [], []
        keys = {tag.key for tag in OFFICIAL_TAGS if tag.family == official.family}
        async with self._uow_factory() as uow:
            rows = await uow.tags.approved(kind=TagSemanticKind.RESTRICTION, authority=TagAuthority.OFFICIAL, keys=keys)
        tiers = sorted(rows, key=lambda row: (row.rules_order, row.id))
        implied = OFFICIAL_TAGS.broader_keys([definition.stable_key])
        return tiers, [tier.id for tier in tiers if tier.stable_key in implied]

    async def public_definition(self, tag_id: int | str) -> TagDefinition | None:
        """Return an approved tag, or None if it is missing or has another status."""
        async with self._uow_factory() as uow:
            definition = await uow.tags.get(tag_id)
            if (
                definition is None
                or definition.withdrawn
                or definition.moderation_status is not TagModerationStatus.APPROVED
            ):
                return None
            return definition


def normalize_proposal(display_name: str, query_name: str | None) -> tuple[str, str | None]:
    name = " ".join(display_name.split())
    if not 1 <= len(name.casefold()) <= 80:
        raise ValidationError(tr(t"tags-tag-name-length = Tag names must contain between 1 and 80 characters."))
    query = (query_name.casefold().strip() or None) if query_name is not None else None
    if query is not None and _QUERY_NAME.fullmatch(query) is None:
        raise ValidationError(
            tr(
                t"tags-names-start-letter = query names must "
                t"start with a letter and contain only lowercase letters, digits, or underscores"
            )
        )
    return name, query
