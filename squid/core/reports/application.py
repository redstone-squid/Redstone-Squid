"""Filing and settling reports against published builds."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from squid.core.accounts.application.ports import AccountRepository
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, build_target
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.models import Build
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditCommand, EditValues, LatestRevision
from squid.core.errors import NotFoundError, ValidationError
from squid.core.i18n import tr
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import REPORT_LIST, REPORT_RESOLVE, REPORT_SUBMIT
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport, ReportGroup
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


class CatalogueReportRepository(Protocol):
    async def file(self, report: CatalogueReport) -> int: ...
    async def open_groups(self, offset: int, limit: int) -> list[ReportGroup]: ...
    async def open_for_build(self, build_id: int) -> list[CatalogueReport]: ...
    async def resolve(
        self, build_id: int, kind: ReportKind | None, status: ReportStatus, reviewer_id: int
    ) -> Sequence[CatalogueReport]: ...


class CatalogueReportUnitOfWork(UnitOfWork, Protocol):
    @property
    def catalogue_reports(self) -> CatalogueReportRepository: ...

    @property
    def accounts(self) -> AccountRepository: ...


@dataclass(frozen=True, slots=True)
class ReportCase:
    """An open report group with the build it is about and the accounts that filed it."""

    group: ReportGroup
    build: Build
    reporters: Mapping[int, Account]

    def reporter(self, report: CatalogueReport) -> Account | None:
        return None if report.reporter_id is None else self.reporters.get(report.reporter_id)


class CatalogueReports:
    """Members report published builds; moderators decide each build's reports of one kind together.

    Maintainers may read reports on their builds and settle incorrect-data reports themselves,
    since fixing the data is theirs to do. Invalid and wrong-category reports need moderators.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory[CatalogueReportUnitOfWork],
        permissions: PermissionService,
        builds: BuildQueryService,
        edits: EditRunner,
    ) -> None:
        self._uow_factory = uow_factory
        self.permissions = permissions
        self.builds = builds
        self._edits = edits

    async def submit(
        self,
        build_id: int,
        kind: ReportKind,
        *,
        note: str | None = None,
        category: BuildCategory | None = None,
        context: ActingContext,
    ) -> int:
        """File a report, or update the caller's open report of the same kind on that build.

        Incorrect-data reports need a note saying what is wrong. Wrong-category reports need a
        category other than the build's own, and take no category otherwise.
        """
        actor = context.effective
        reporter_id = actor.require_account_id()
        await self.permissions.require(actor, REPORT_SUBMIT)
        note = (note or "").strip() or None
        if note is not None and len(note) > 2000:
            raise ValidationError(tr(t"reports-note-length = Keep the note under 2000 characters."))
        if kind is ReportKind.INCORRECT_DATA and note is None:
            raise ValidationError(tr(t"reports-note-required = Say what is wrong so it can be fixed."))
        build = await self.builds.get_public(build_id, context=context)
        if (kind is ReportKind.WRONG_CATEGORY) != (category is not None) or category == build.category:
            raise ValidationError(tr(t"reports-category-required = Choose the category this build belongs in instead."))
        async with self._uow_factory() as uow:
            report = CatalogueReport(
                build_id=build_id, kind=kind, category=category, note=note, reporter_id=reporter_id
            )
            report_id = await uow.catalogue_reports.file(report)
            await uow.commit()
            return report_id

    async def open_groups(self, offset: int, limit: int, *, context: ActingContext) -> list[ReportGroup]:
        await self.permissions.require(context.effective, REPORT_LIST)
        async with self._uow_factory() as uow:
            return await uow.catalogue_reports.open_groups(offset, limit)

    async def open_cases(self, offset: int, limit: int, *, context: ActingContext) -> list[ReportCase]:
        """Page open groups as `open_groups` does, with their builds and reporters loaded for moderators."""
        groups = await self.open_groups(offset, limit, context=context)
        builds = {
            build.id: build for build in await self.builds.get_many([g.build_id for g in groups], context=context)
        }
        reporter_ids = {r.reporter_id for g in groups for r in g.reports if r.reporter_id is not None}
        async with self._uow_factory() as uow:
            reporters = await uow.accounts.get_many(list(reporter_ids))
        return [ReportCase(g, builds[g.build_id], reporters) for g in groups if g.build_id in builds]

    async def open_for_build(self, build_id: int, *, context: ActingContext) -> list[CatalogueReport]:
        """Open reports on a build, for its maintainers and moderators."""
        if not await self._maintains(build_id, context):
            await self.permissions.require(context.effective, REPORT_LIST)
        async with self._uow_factory() as uow:
            return await uow.catalogue_reports.open_for_build(build_id)

    async def resolve(
        self, build_id: int, kind: ReportKind, status: ReportStatus, *, context: ActingContext
    ) -> list[CatalogueReport]:
        """Close every open report of this kind on the build, and return them.

        Raises:
            NotFoundError: There were no open reports to close.
        """
        actor = context.effective
        reviewer_id = actor.require_account_id()
        if status is ReportStatus.OPEN:
            raise ValidationError
        if kind is not ReportKind.INCORRECT_DATA or not await self._maintains(build_id, context):
            await self.permissions.require(actor, REPORT_RESOLVE)
        async with self._uow_factory() as uow:
            closed = list(await uow.catalogue_reports.resolve(build_id, kind, status, reviewer_id))
            if not closed:
                raise NotFoundError
            await uow.commit()
            return closed

    async def take_down(self, build_id: int, feedback: str | None, *, context: ActingContext) -> list[CatalogueReport]:
        """Reject a published build and close every open report on it as actioned.

        The build leaves the catalogue and its maintainers are told, with `feedback` as the reason.
        Reports of other kinds close too, since there is nothing left to fix. Undoing the take-down
        from build history returns the build to review.
        """
        actor = context.effective
        reviewer_id = actor.require_account_id()
        await self.permissions.require(actor, REPORT_RESOLVE)
        status = {"submission_status": BuildStatus.REJECTED.value, "feedback": (feedback or "").strip() or None}
        await self._edits.execute(
            EditCommand(BUILD_STATUS_EDIT, (LatestRevision(build_target(build_id)),), EditValues.of(status)),
            context=context,
        )
        async with self._uow_factory() as uow:
            closed = list(await uow.catalogue_reports.resolve(build_id, None, ReportStatus.ACTIONED, reviewer_id))
            await uow.commit()
            return closed

    async def _maintains(self, build_id: int, context: ActingContext) -> bool:
        build = await self.builds.get(build_id, context=context)
        return build is not None and build.is_maintainer(context.effective.linked_account_id)
