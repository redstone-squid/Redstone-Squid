"""Record maintenance and inspection for staff."""

from collections.abc import Sequence
from dataclasses import replace

from squid.core.actors import ActingContext, application_operation
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application.computation import RecordComputationService
from squid.core.records.application.models import (
    PublishedRecordResult,
    RebuildSummary,
    RecomputeItem,
    RecomputeTarget,
    RecordDrift,
    RecordGap,
    RecordInspection,
    RecordNameDiagnostic,
    RecordReleaseAlias,
)
from squid.core.records.application.ports import (
    RecordUnitOfWork,
)
from squid.core.records.domain import BuildKind, RecordVersionShortcut
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.errors import NoMatchingRecordCategoryError, RecordNotFoundError
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition


class RecordAdministrationService:
    """Authorize staff record maintenance: the version pin, rebuilds and the backstop."""

    def __init__(
        self,
        computation: RecordComputationService,
        permissions: PermissionService,
        *,
        uow_factory: UnitOfWorkFactory[RecordUnitOfWork],
    ) -> None:
        self._computation = computation
        self._permissions = permissions
        self._uow_factory = uow_factory

    async def rebuild(
        self,
        *,
        context: ActingContext,
        kinds: Sequence[BuildKind],
    ) -> RebuildSummary:
        """Refresh the current release and recompute every record of `kinds`."""
        with context.scope():
            await self._permissions.require(context.effective, RECORD_ENTRY_REBUILD)
            async with self._uow_factory() as uow:
                await uow.records.refresh_current_version()
                await uow.commit()
            return await self._computation.rebuild(kinds=kinds, context=context)

    @application_operation
    async def set_version_alias(
        self, edition: Edition, name: str, version_id: int, *, context: ActingContext
    ) -> RecordReleaseAlias:
        await self._permissions.require(context.effective, RECORD_ENTRY_REBUILD)
        async with self._uow_factory() as uow:
            alias = await uow.records.set_version_alias(edition, name, version_id)
            await uow.commit()
        return alias

    async def request_backstop(self, *, kinds: Sequence[BuildKind], context: ActingContext) -> None:
        """Queue a full recompute of `kinds` that reports every unexplained difference as drift."""
        with context.scope():
            await self._permissions.require(context.effective, RECORD_ENTRY_REBUILD)
            async with self._uow_factory() as uow:
                await uow.records.request_full_recompute(kinds, target=RecomputeTarget.BACKSTOP)
                await uow.commit()


class RecordService:
    """Query published records, add exact categories, and inspect or requeue records.

    Automatic computation bounds the number of restriction combinations it
    generates. A lookup can request a more specific category; if a confirmed
    build qualifies, the service saves it and queues its records.
    """

    def __init__(
        self,
        computation: RecordComputationService,
        *,
        permissions: PermissionService,
        uow_factory: UnitOfWorkFactory[RecordUnitOfWork],
    ) -> None:
        self._uow_factory = uow_factory
        self._computation = computation
        self._permissions = permissions

    @application_operation
    async def gaps(self, *, kind: BuildKind | None = None, context: ActingContext) -> Sequence[RecordGap]:
        """Return decisive facts missing from current record results."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.records.list_gaps(kind=kind)

    @application_operation
    async def title_gaps(
        self, *, kind: BuildKind | None = None, context: ActingContext
    ) -> Sequence[RecordNameDiagnostic]:
        """Return current record names requiring tag review."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.records.list_title_gaps(kind=kind)

    @application_operation
    async def get(self, result_id: int, *, context: ActingContext) -> PublishedRecordResult | None:
        """Return one current record result."""
        async with self._uow_factory() as uow:
            return await uow.records.get_published_record(result_id)

    @application_operation
    async def request_recompute(self, record_id: int, *, context: ActingContext) -> bool:
        """Queue every criterion of a record's category; return False for an unknown record."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            queued = await uow.records.request_record_recompute(record_id)
            await uow.commit()
        return queued

    @application_operation
    async def restrict_record(self, record_id: int, restrictions: frozenset[int], *, context: ActingContext) -> int:
        """Request the selected record's category with additional restrictions in every maintained scope."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            categories = await uow.records.record_categories(frozenset({record_id}))
        for _, key in categories:
            if (identity := CategoryIdentity.from_key(key)) is not None:
                narrowed = replace(
                    identity, restriction_ids=tuple(sorted(restrictions.union(identity.restriction_ids)))
                )
                return await self.lookup_or_materialize(narrowed, context=context)
        raise RecordNotFoundError(record_id)

    @application_operation
    async def lookup_or_materialize(self, identity: CategoryIdentity, *, context: ActingContext) -> int:
        """Save a valid exact category and queue its records; return how many were queued.

        A saved category is kept in every maintained version scope, so it needs a
        qualifying build in some version but not in each one.
        """
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            await uow.record_candidates.begin_computation()
            source = tuple(await uow.record_candidates.list_confirmed(identity.kind))
            category = self._computation.planner.requested_category(identity, source, competing_only=True)
            if category is None:
                raise NoMatchingRecordCategoryError(kind=identity.kind.value, category_key=identity.key)
            rules_revision_id = await uow.records.active_rules_revision_id()
            queued = await uow.records.save_requested_category(
                rules_revision_id, identity, self._computation.format_record_titles(category)
            )
            await uow.commit()
        return queued

    @application_operation
    async def inspect(
        self, title_id: int, *, version: str = RecordVersionShortcut.ALL_TIME, context: ActingContext
    ) -> RecordInspection | None:
        """Compute a title in one scope from current builds and compare it with what is published.

        `version` is `all_time`, a release ID or an alias. Nothing is published. The
        comparison covers holders, gaps and the members of the title's category.
        """
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            stored = await uow.records.stored_record(title_id, version)
        if stored is None:
            return None
        return await self._computation.inspect(stored, context=context)

    @application_operation
    async def recompute_queue(
        self, *, selector: PageSelector, page_size: int, context: ActingContext
    ) -> Page[RecomputeItem]:
        """Return pending and failed recompute requests, oldest first."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.records.list_recompute_queue(selector=selector, page_size=page_size)

    @application_operation
    async def drift(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20, context: ActingContext
    ) -> Page[RecordDrift]:
        """Return backstop differences, newest first."""
        await self._permissions.require(context.effective, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.records.list_drift(selector=selector, page_size=page_size)
