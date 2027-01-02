"""What the creator service needs from storage, and the read models it returns."""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from whenever import Instant

from squid.core.builds.application.ports import BuildEditingUnitOfWork, CreditDetailRepository
from squid.core.builds.history import HistoryActor
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.names import CreditedNameCount, CreditedNameOwnership
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import CreatorProfileRecord, PublicHandle
from squid.core.creators.models import Creator, CreatorHandle, CreatorSuggestion, CreditedNameEntry, SelectedCredit
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application.ports import PermissionUnitOfWork


@dataclass(frozen=True, slots=True)
class FoundChannel:
    """A YouTube channel, with its permanent ID and the handle it has now."""

    handle: Handle
    title: str


class ChannelLookupError(Exception):
    """YouTube did not answer, which says nothing about whether the channel exists."""


class ChannelFinder(Protocol):
    async def find(self, handle: Handle) -> FoundChannel | None:
        """Return the channel a handle leads to, or None if there is none. Raises ChannelLookupError."""
        ...


class SuggestionList(StrEnum):
    """The lists of suggestions people can read."""

    QUEUE = "queue"
    """Pending ones staff can settle, oldest first."""
    MINE = "mine"
    """The caller's own, newest first."""
    HISTORY = "history"
    """What was approved for one creator, newest first."""


@dataclass(frozen=True, slots=True)
class CreatorRef:
    """A creator named in a suggestion. Staff read names even of hidden and proposed creators."""

    id: UUID
    name: str | None
    avatar_url: str | None
    claimed: bool
    provisional: bool
    build_count: int


@dataclass(frozen=True, slots=True)
class ReviewedCredit:
    """A selected credit as staff decide it: its build's names and the credit's current owner.

    The build's names are null when it no longer exists, and `owner` when nobody owns the credit.
    """

    credit_id: UUID
    build_id: int
    credited_as: str
    catalogue_name: CatalogueName | None
    given_name: str | None
    owner: CreatorRef | None


@dataclass(frozen=True, slots=True)
class ReviewedHandle:
    """A suggested handle, and who else has it, staff-only handles included."""

    handle: PublicHandle
    decision: str | None
    matches: tuple[CreatorRef, ...]


@dataclass(frozen=True, slots=True)
class SuggestionReview:
    """A suggestion with what staff need to settle it."""

    suggestion: CreatorSuggestion
    source: str
    """Where the suggester learned this. Left out for the public when it may quote a staff-only handle."""
    creator: CreatorRef | None
    merge: CreatorRef | None
    suggested_by: HistoryActor | None
    resolved_by: HistoryActor | None
    evidence: tuple[PublicHandle, ...]
    """The suggester's own linked identities, private ones too, when they say the page is theirs."""
    handles: tuple[ReviewedHandle, ...]
    removed: tuple[PublicHandle, ...]
    credits: tuple[ReviewedCredit, ...]
    decide_after: Instant | None
    """When staff may decide without the owner's answer; null when no answer is needed."""

    @property
    def subject(self) -> str | None:
        """Who it is about, as far as the reader may know."""
        suggestion = self.suggestion
        if self.creator is not None and self.creator.name:
            return self.creator.name
        return suggestion.display_name or next(iter(suggestion.names), None)


class CreatorRepository(CreditDetailRepository, Protocol):
    async def get_name(self, name: int | str) -> CreditedNameEntry | None:
        """Find a name that approved builds credit, by ID or by any spelling of it."""
        ...

    async def credit_ownership(self, name_id: int, *, viewer_account_id: int | None) -> CreditedNameOwnership: ...

    async def published_credits(self, name_id: int) -> tuple[UUID, ...]:
        """Every credit under a name on approved builds, whoever owns it."""
        ...

    async def profile(self, public_id: UUID) -> CreatorProfileRecord | None: ...

    async def credited_names(self, creator_id: int) -> tuple[CreditedNameCount, ...]:
        """Names published builds credit the creator under, counting only what anyone may know."""
        ...

    async def credit_owners(self, build_id: int) -> dict[int, UUID]: ...

    async def find(self, public_id: UUID) -> Creator | None:
        """The creator a public ID leads to after merges."""
        ...

    async def with_id(self, platform: Platform, stable_id: str) -> Creator | None: ...

    async def canonical(self, creator_id: int) -> int: ...

    async def of_account(self, account_id: int) -> Creator: ...

    async def lock(self, creator_ids: Collection[int]) -> dict[int, Creator]:
        """Lock unmerged creators in ID order. Raises CreatorNotFoundError if one was merged meanwhile."""
        ...

    def add(self, row: Creator | CreatorSuggestion) -> None: ...

    async def flush(self) -> None: ...

    async def delete(self, creator: Creator) -> None:
        """Delete a proposed creator, returning its credits to nobody."""
        ...

    async def handles(self, creator_id: int) -> tuple[CreatorHandle, ...]:
        """The handles of a creator and everyone merged into it."""
        ...

    async def removed(self, handles: Iterable[Handle]) -> bool:
        """Whether a person asked us to remove any of these handles."""
        ...

    async def add_handle(self, creator: Creator, handle: Handle, *, is_public: bool) -> None:
        """Add a handle, or change who may see it. Raises HandleTakenError if someone else has its stable ID."""
        ...

    async def remove_handles(self, creator: Creator, handle_ids: Collection[int], *, forget: bool) -> None:
        """Delete the creator's handles with these IDs.

        `forget` also erases them from its suggestions and refuses them from now on.
        """
        ...

    async def select_credits(
        self, creator: Creator, credit_ids: Collection[UUID], *, build_id: int | None
    ) -> dict[str, SelectedCredit]:
        """Snapshot credits the creator does not own yet, on published builds or `build_id`."""
        ...

    async def give_credits(
        self, creator: Creator, selected: dict[str, SelectedCredit], credit_ids: Collection[UUID], *, reassign: bool
    ) -> None: ...

    async def merge(self, absorbed: Creator, survivor: Creator) -> None: ...

    async def unmerge(self, creator_id: int) -> None: ...

    async def queue_builds(self, creator_id: int) -> None:
        """Reindex the creator's builds after something changed who the public sees behind them."""
        ...

    async def lock_suggestion(self, suggestion_id: int) -> CreatorSuggestion | None: ...

    async def pending_count(self, account_id: int) -> int: ...

    async def pending_for(self, creator_id: int) -> Sequence[CreatorSuggestion]: ...

    async def suggestions(
        self,
        kind: SuggestionList,
        *,
        selector: PageSelector,
        page_size: int,
        account_id: int | None = None,
        creator_id: int | None = None,
        build_id: int | None = None,
        suggestion_id: int | None = None,
        settled: bool = False,
    ) -> Page[CreatorSuggestion]: ...

    async def review(
        self, suggestions: Sequence[CreatorSuggestion], *, private: bool
    ) -> tuple[SuggestionReview, ...]: ...


class CreatorUnitOfWork(BuildEditingUnitOfWork, PermissionUnitOfWork, Protocol):
    @property
    def creators(self) -> CreatorRepository: ...
