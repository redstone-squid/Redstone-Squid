"""Record maintenance and inspection for staff."""

from collections.abc import Mapping, Sequence
from dataclasses import replace

from squid.core.actors import Actor
from squid.core.builds.domain.models import BuildKind
from squid.core.errors import ValidationError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application.computation import RecordComputationService
from squid.core.records.application.computation.batch import RebuildSummary
from squid.core.records.application.computation.brackets import EditionBuilds
from squid.core.records.application.doors.any_opening import OpeningRecordQuery
from squid.core.records.application.inspection import (
    RecomputeItem,
    RecordDrift,
    RecordInspection,
    RecordMissingFacts,
    RecordNameDiagnostic,
)
from squid.core.records.application.ports import (
    RecordUnitOfWork,
)
from squid.core.records.application.read_models import RecordReleaseAlias
from squid.core.records.domain import RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.models import RECORD_KINDS, RecomputeTarget
from squid.core.records.errors import NoMatchingRecordCategoryError, RecordNotFoundError
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition


class RecordAdministrationService:
    """Authorize staff record maintenance: the version pin, rebuilds and the audit."""

    def __init__(
        self,
        computation: RecordComputationService,
        permissions: PermissionService,
        *,
        uow_factory: UnitOfWorkFactory[RecordUnitOfWork],
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._computation = computation
        self._permissions = permissions
        self._uow_factory = uow_factory

    async def rebuild(self, *, kinds: Sequence[BuildKind]) -> RebuildSummary:
        """Refresh the current release and recompute every record of `kinds`."""
        await self._permissions.require(self._actor, RECORD_ENTRY_REBUILD)
        async with self._uow_factory() as uow:
            await uow.record_settings.refresh_current_version()
            await uow.commit()
        return await self._computation.rebuild(kinds=kinds)

    async def set_version_alias(self, edition: Edition, name: str, version_id: int) -> RecordReleaseAlias:
        await self._permissions.require(self._actor, RECORD_ENTRY_REBUILD)
        async with self._uow_factory() as uow:
            alias = await uow.record_settings.set_version_alias(edition, name, version_id)
            await uow.commit()
        return alias

    async def request_audit(self, *, kinds: Sequence[BuildKind]) -> None:
        """Queue a full recompute of `kinds` that reports every unexplained difference as drift."""
        await self._permissions.require(self._actor, RECORD_ENTRY_REBUILD)
        if any(kind not in RECORD_KINDS for kind in kinds):
            msg = "Only doors, entrances, extenders and utilities have records."
            raise ValidationError(msg)
        async with self._uow_factory() as uow:
            await uow.record_queue.request_full(kinds, target=RecomputeTarget.AUDIT)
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
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._uow_factory = uow_factory
        self._computation = computation
        self._permissions = permissions

    async def gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordMissingFacts]:
        """Return decisive facts missing from current record results."""
        await self._permissions.require(self._actor, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.record_diagnostics.list_gaps(kind=kind)

    async def title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]:
        """Return current record names requiring tag review."""
        await self._permissions.require(self._actor, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.record_diagnostics.list_title_gaps(kind=kind)

    async def request_recompute(self, record_id: int) -> bool:
        """Queue every criterion of a record's category; return False for an unknown record."""
        await self._permissions.require(self._actor, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            queued = await uow.record_queue.request_record(record_id)
            await uow.commit()
        return queued

    async def restrict_record(self, record_id: int, restrictions: frozenset[int]) -> Mapping[RecordCriterion, int]:
        """Request the selected record's category with additional restrictions in every maintained scope."""
        await self._permissions.require(self._actor, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            categories = await uow.record_publication.record_categories(frozenset({record_id}))
        for _, identity in categories:
            narrowed = replace(identity, restriction_ids=tuple(sorted(restrictions.union(identity.restriction_ids))))
            return await self.lookup_or_materialize(narrowed)
        raise RecordNotFoundError(record_id)

    async def lookup_or_materialize(
        self, identity: CategoryIdentity, *, trapdoor: bool = False
    ) -> Mapping[RecordCriterion, int]:
        """Save a valid exact category and queue its records; return their IDs.

        `trapdoor` adds the trapdoor restriction to a skydoor category.

        A saved category is kept in every maintained version scope, so it needs a
        qualifying build in some version but not in each one.
        """
        await self._permissions.require(self._actor, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            await uow.record_candidates.begin_computation()
            if trapdoor and (trapdoor_id := await uow.record_queries.trapdoor_id()) is not None:
                identity = replace(identity, restriction_ids=tuple(sorted({*identity.restriction_ids, trapdoor_id})))
            return await self._save(uow, identity)

    async def save_opening(self, query: OpeningRecordQuery) -> int:
        """Save the door record a signed-in account wants to follow, and return its ID.

        Any account may, so callers limit how often each one does.
        """
        self._actor.require_account_id()
        async with self._uow_factory() as uow:
            await uow.record_candidates.begin_computation()
            tags = query.category(
                await uow.record_candidates.tags((*query.pattern_slugs, *query.restriction_slugs)),
                await uow.record_candidates.trapdoor(),
            )
            return (await self._save(uow, tags.at(query.opening)))[query.criterion]

    async def _save(self, uow: RecordUnitOfWork, identity: CategoryIdentity) -> Mapping[RecordCriterion, int]:
        edition = identity.edition
        builds = await uow.record_candidates.list_confirmed(identity.kind)
        pool = EditionBuilds((b.for_edition(edition) for b in builds if edition in b.editions), edition).scope(None)
        category = self._computation.planner.category(pool, identity)
        if category is None:
            raise NoMatchingRecordCategoryError(kind=identity.kind.value, category=repr(identity))
        rules_revision_id = await uow.record_settings.active_rules_revision_id(identity.kind)
        queued = await uow.record_publication.save_requested_category(
            rules_revision_id, identity, self._computation.format_record_titles(category)
        )
        await uow.commit()
        return queued

    async def inspect(
        self, record_id: int, *, version: str = RecordVersionShortcut.ALL_TIME
    ) -> RecordInspection | None:
        """Compute a record in one scope from current builds and compare it with what is published.

        `version` is `all_time`, a release ID or an alias. Nothing is published. The
        comparison covers holders, gaps and the members of the record's category.
        """
        await self._permissions.require(self._actor, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            stored = await uow.record_diagnostics.stored_record(record_id, version)
        if stored is None:
            return None
        return await self._computation.inspect(stored)

    async def recompute_queue(self, *, selector: PageSelector, page_size: int) -> Page[RecomputeItem]:
        """Return pending and failed recompute requests, oldest first."""
        await self._permissions.require(self._actor, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.record_queue.list_items(selector=selector, page_size=page_size)

    async def drift(self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20) -> Page[RecordDrift]:
        """Return audit differences, newest first."""
        await self._permissions.require(self._actor, RECORD_ENTRY_INSPECT)
        async with self._uow_factory() as uow:
            return await uow.record_diagnostics.list_drift(selector=selector, page_size=page_size)
