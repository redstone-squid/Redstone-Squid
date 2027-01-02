"""Build application ports."""

from collections.abc import Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from squid.core.builds.application.queries import BuildAccess
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.compatibility import PendingVersionResults
from squid.core.builds.domain.credits import Credit
from squid.core.builds.history import BuildEditActor, HistoryOperation
from squid.core.builds.models import Build
from squid.core.conversations.application import ConversationRepository
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.schematics.domain.models import SchematicLicense
from squid.core.submissions.domain.build_edit import DraftFileEdit
from squid.core.unit_of_work import UnitOfWork


@dataclass(frozen=True, slots=True)
class BuildSchematicSummary:
    """Public featured-file identity and saved measurements for a build card.

    This small value keeps build rendering independent of the full schematic
    analysis model. SchematicServiceSummaryProvider selects these fields from
    that model when a featured schematic is available.
    """

    width: int
    height: int
    length: int
    schematic_id: int
    download_url: str | None
    """None, like `license`, when people may only view it in 3D."""
    filename: str | None
    multiple_files: bool
    license: SchematicLicense | None


class BuildEditing(Protocol):
    """Declare attribution once for all build writes in the current transaction."""

    def editing(
        self,
        *,
        actor: BuildEditActor,
        source: str,
        operation: HistoryOperation = "edit",
        comment: str | None = None,
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
    ) -> AbstractAsyncContextManager[None]:
        """Attribute all build changes in this transaction to an account ID or named system actor.

        Open one scope before mutation. Scope exit flushes changes; the transaction owner
        commits inside or after the scope. Exceptions roll back, and nested scopes fail.
        Meaningful build writes outside the scope are rejected by the database.
        """
        ...


class BuildEditingUnitOfWork(UnitOfWork, Protocol):
    @property
    def builds(self) -> BuildEditing: ...


class BuildRepository(BuildEditing, Protocol):
    """Persistence operations required by the build application service."""

    async def apply_files(self, build: Build, files: DraftFileEdit, author_account_id: int) -> None: ...

    async def has_schematic(self, build_id: int, *, without: Sequence[int] = ()) -> bool:
        """Whether the build keeps a schematic once those in `without` are removed."""
        ...

    async def get(self, build_id: int) -> Build | None: ...

    async def get_many(self, build_ids: Sequence[int]) -> Sequence[Build]: ...

    async def get_for_update(self, build_id: int) -> Build | None: ...

    async def get_by_source_submission_draft_id(self, draft_id: UUID) -> Build | None: ...

    async def next_attachment_review(self, after: int) -> int | None: ...

    async def list_for_source_message(self, message_id: int) -> Sequence[BuildAccess]: ...

    async def save(self, build: Build) -> None:
        """Save the build. Creators its credits nominate are linked if it is published, and wait for approval if not."""
        ...

    async def nominated_creators(self, credits: Iterable[Credit]) -> dict[UUID, int]:
        """Resolve nominated creators; raises InvalidBuildError if one is missing or hidden."""
        ...

    async def change_category(self, current: Build, target: Build) -> int:
        """Replace the locked `current` build's category facts with `target`'s and return the new revision."""
        ...

    async def set_status(self, build: Build, status: BuildStatus) -> None: ...

    async def approve(self, build: Build) -> None: ...

    async def reject(self, build: Build) -> None: ...


class BuildLockManager(Protocol):
    """Coordinate build leases that child tasks can inherit and reenter."""

    async def acquire(self, build_id: int, *, blocking: bool, timeout: float) -> bool: ...

    async def release(self, build_id: int) -> None: ...

    def locked(self, build_id: int, *, timeout: float = 30) -> AbstractAsyncContextManager[None]: ...

    async def clean_stale(self) -> None: ...


class BuildSchematicSummaryProvider(Protocol):
    """Read the featured schematic facts needed to display a build."""

    async def summary_for(self, build_id: int) -> BuildSchematicSummary | None: ...


class CreditDetailRepository(Protocol):
    async def file_credit_details(self, build_id: int, credits: Sequence[Credit], *, account_id: int) -> None:
        """File the details on a saved build's credits as suggestions, for staff to settle.

        `credits` are the ones just saved, in order. Details about someone who manages their own page,
        and anything already known or removed at the person's request, are left out.
        """
        ...


class BuildUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def builds(self) -> BuildRepository: ...

    @property
    def creators(self) -> CreditDetailRepository: ...

    @property
    def conversations(self) -> ConversationRepository:
        """Where edits under review and decisions are recorded."""
        ...


class VersionReportRepository(Protocol):
    async def report(
        self, build_id: int, version: str, *, compatible: bool, account_id: int, confirmed: bool
    ) -> None: ...

    async def list_pending(
        self, build_id: int | None, offset: int = 0, limit: int | None = None
    ) -> list[PendingVersionResults]: ...

    async def page_pending(self, selector: PageSelector, page_size: int) -> Page[PendingVersionResults]: ...

    async def settle_reports(
        self, build_id: int, version: str, *, compatible: bool | None, reviewer_id: int
    ) -> list[int | None]: ...


class BuildCompatibilityUnitOfWork(BuildUnitOfWork, Protocol):
    @property
    def version_reports(self) -> VersionReportRepository: ...
