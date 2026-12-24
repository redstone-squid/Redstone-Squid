"""Filing and settling reports against published builds and records."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from squid.core.accounts.application.ports import AccountRepository
from squid.core.accounts.models import Account
from squid.core.actors import Actor, AnonymousActor, WorkerActor
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, build_target
from squid.core.builds.application.queries import private_build_submitter
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.models import Build
from squid.core.conversations.reasons import ReasonChoice
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditCommand, EditValues, LatestRevision
from squid.core.errors import AuthenticationError, NotFoundError, ValidationError
from squid.core.i18n import tr
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain import PermissionCheck
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
    REPORT_RESOLVE,
    REPORT_SUBMIT,
)
from squid.core.permissions.errors import require_check
from squid.core.records.application.queries import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordDetail
from squid.core.records.errors import RecordNotFoundError
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport, ReportGroup
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


class CatalogueReportRepository(Protocol):
    async def file(self, report: CatalogueReport) -> int: ...
    async def inbox_group(
        self, offset: int, *, all_builds: bool, submitter_id: int | None
    ) -> tuple[ReportGroup | None, bool]: ...
    async def open_groups(
        self, selector: PageSelector, page_size: int, *, all_builds: bool, submitter_id: int | None
    ) -> Page[ReportGroup]: ...
    async def open_for_build(self, build_id: int) -> list[CatalogueReport]: ...
    async def resolve_build(
        self, build_id: int, kind: ReportKind | None, status: ReportStatus, reviewer_id: int
    ) -> Sequence[CatalogueReport]: ...
    async def resolve_record(
        self, record_id: int, status: ReportStatus, reviewer_id: int
    ) -> Sequence[CatalogueReport]: ...


class HumanCheck(Protocol):
    """Tells a person from a script, for visitors who report without signing in."""

    async def passes(self, token: str) -> bool: ...


class CatalogueReportUnitOfWork(UnitOfWork, Protocol):
    @property
    def catalogue_reports(self) -> CatalogueReportRepository: ...

    @property
    def accounts(self) -> AccountRepository: ...


@dataclass(frozen=True, slots=True)
class ReportCase:
    """An open report group with the build or record it is about and the accounts that filed it."""

    group: ReportGroup
    build: Build | None
    record: PublicRecordDetail | None
    reporters: Mapping[int, Account]

    def reporter(self, report: CatalogueReport) -> Account | None:
        return None if report.reporter_id is None else self.reporters.get(report.reporter_id)


class CatalogueReports:
    """Visitors report published builds and records; moderators decide each subject's reports of one kind together.

    Signed-out visitors may report too when `human_check` is set: each report needs a token showing
    a person sent it, and is filed without a reporter, so it never replaces an earlier one. Maintainers may read reports on their builds and settle incorrect-data reports themselves,
    since fixing the data is theirs to do. Other reports need moderators.
    """

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory[CatalogueReportUnitOfWork],
        permissions: PermissionService,
        builds: BuildQueryService,
        records: PublicRecordQueryService,
        edits: EditRunner,
        human_check: HumanCheck | None = None,
        *,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._uow_factory = uow_factory
        self.permissions = permissions
        self.builds = builds
        self.records = records
        self._edits = edits
        self._human_check = human_check

    async def submit(
        self,
        build_id: int,
        kind: ReportKind,
        *,
        note: str | None = None,
        category: BuildCategory | None = None,
        human_proof: str | None = None,
    ) -> int:
        """File a report, or update the caller's open report of the same kind on that build.

        Incorrect-data reports need a note saying what is wrong. Wrong-category reports need a
        category other than the build's own, and take no category otherwise. Better-build
        reports are about records and go through `submit_for_record`. `human_proof` is the
        signed-out visitor's human-check token.
        """
        reporter_id = await self._require_reporter(human_proof)
        note = _clean(note)
        if kind is ReportKind.BETTER_BUILD:
            raise ValidationError
        if kind is ReportKind.INCORRECT_DATA and note is None:
            raise ValidationError(tr(t"reports-note-required = Say what is wrong so it can be fixed."))
        build = await self.builds.get_public(build_id)
        if (kind is ReportKind.WRONG_CATEGORY) != (category is not None) or category == build.category:
            raise ValidationError(tr(t"reports-category-required = Choose the correct build kind."))
        return await self._file(
            CatalogueReport(build_id=build_id, kind=kind, category=category, note=note, reporter_id=reporter_id)
        )

    async def submit_for_record(self, record_id: int, note: str | None, *, human_proof: str | None = None) -> int:
        """Report that another build should hold a record, or update the caller's open report on it.

        The note names the build: a link to it, or a description when nobody has submitted it.
        """
        reporter_id = await self._require_reporter(human_proof)
        note = _clean(note)
        if note is None:
            raise ValidationError(tr(t"reports-better-build-required = Say which build should hold this record."))
        if await self.records.get(record_id) is None:
            raise RecordNotFoundError(record_id)
        return await self._file(
            CatalogueReport(record_id=record_id, kind=ReportKind.BETTER_BUILD, note=note, reporter_id=reporter_id)
        )

    async def open_groups(self, selector: PageSelector, page_size: int) -> Page[ReportGroup]:
        grants = await self.permissions.check(self._actor, REPORT_LIST, BUILD_SUBMISSION_VIEW_PENDING)
        can_list, can_view_pending = grants.decisions
        require_check(PermissionCheck((can_list,)))
        async with self._uow_factory() as uow:
            return await uow.catalogue_reports.open_groups(
                selector,
                page_size,
                all_builds=isinstance(self._actor, WorkerActor) or can_view_pending.allowed,
                submitter_id=private_build_submitter(self._actor),
            )

    async def inbox_case(self, offset: int) -> tuple[ReportCase | None, bool]:
        """Load the visible case at offset and report whether another visible case follows."""
        grants = await self.permissions.check(self._actor, REPORT_LIST, BUILD_SUBMISSION_VIEW_PENDING)
        can_list, can_view_pending = grants.decisions
        require_check(PermissionCheck((can_list,)))
        all_builds = isinstance(self._actor, WorkerActor) or can_view_pending.allowed
        async with self._uow_factory() as uow:
            group, more = await uow.catalogue_reports.inbox_group(
                offset, all_builds=all_builds, submitter_id=private_build_submitter(self._actor)
            )
        cases = await self._cases((group,)) if group is not None else []
        return (cases[0], more) if cases else (None, False)

    async def open_cases(self, selector: PageSelector, page_size: int) -> Page[ReportCase]:
        """Page open groups as `open_groups` does, with their subjects and reporters loaded for moderators.

        A group whose build or record has left the public catalogue is left out.
        """
        page = await self.open_groups(selector, page_size)
        return Page(tuple(await self._cases(page.items)), page.total, page.next, page.prev)

    async def _cases(self, groups: Sequence[ReportGroup]) -> list[ReportCase]:
        build_ids = [g.build_id for g in groups if g.build_id is not None]
        builds = {build.id: build for build in await self.builds.get_many(build_ids)}
        # Few records are reported at once, so each is read as its page would read it.
        records = {g.record_id: await self.records.get(g.record_id) for g in groups if g.record_id is not None}
        reporter_ids = {r.reporter_id for g in groups for r in g.reports if r.reporter_id is not None}
        async with self._uow_factory() as uow:
            reporters = await uow.accounts.map_by_id(list(reporter_ids))
        cases = []
        for g in groups:
            build = None if g.build_id is None else builds.get(g.build_id)
            record = None if g.record_id is None else records[g.record_id]
            if build is not None or record is not None:
                cases.append(ReportCase(g, build, record, reporters))
        return cases

    async def open_for_build(self, build_id: int) -> list[CatalogueReport]:
        """Open reports on a build, for its maintainers and moderators."""
        if not await self._maintains(build_id):
            await self.permissions.require(self._actor, REPORT_LIST)
        async with self._uow_factory() as uow:
            return await uow.catalogue_reports.open_for_build(build_id)

    async def resolve_build(self, build_id: int, kind: ReportKind, status: ReportStatus) -> list[CatalogueReport]:
        """Close every open report of this kind on the build, and return them.

        Raises:
            NotFoundError: There were no open reports to close.
        """
        reviewer_id = self._actor.require_account_id()
        if status is ReportStatus.OPEN:
            raise ValidationError
        if kind is not ReportKind.INCORRECT_DATA or not await self._maintains(build_id):
            await self.permissions.require(self._actor, REPORT_RESOLVE)
        async with self._uow_factory() as uow:
            closed = list(await uow.catalogue_reports.resolve_build(build_id, kind, status, reviewer_id))
            if not closed:
                raise NotFoundError
            await uow.commit()
            return closed

    async def resolve_record(self, record_id: int, status: ReportStatus) -> list[CatalogueReport]:
        """Close every open report on the record, and return them.

        Raises:
            NotFoundError: There were no open reports to close.
        """
        reviewer_id = self._actor.require_account_id()
        if status is ReportStatus.OPEN:
            raise ValidationError
        await self.permissions.require(self._actor, REPORT_RESOLVE)
        async with self._uow_factory() as uow:
            closed = list(await uow.catalogue_reports.resolve_record(record_id, status, reviewer_id))
            if not closed:
                raise NotFoundError
            await uow.commit()
            return closed

    async def take_down(
        self, build_id: int, reasons: Sequence[ReasonChoice] = (), message: str | None = None
    ) -> list[CatalogueReport]:
        """Reject a published build and close every open report on it as actioned.

        The build leaves the catalogue, and its conversation tells its maintainers the reasons and
        `message`. Reports of other kinds close too, since there is nothing left to fix. Undoing
        the take-down from build history returns the build to review.

        Raises:
            BuildNotPublishedError: The build is not published, such as after another take-down.
        """
        actor = self._actor
        reviewer_id = actor.require_account_id()
        await self.permissions.require(actor, REPORT_RESOLVE)
        status = {
            "submission_status": BuildStatus.REJECTED.value,
            "take_down": True,
            "reasons": [reason.model_dump(mode="json") for reason in reasons],
            "message": message,
        }
        await self._edits.execute(
            EditCommand(BUILD_STATUS_EDIT, (LatestRevision(build_target(build_id)),), EditValues.of(status))
        )
        async with self._uow_factory() as uow:
            closed = list(await uow.catalogue_reports.resolve_build(build_id, None, ReportStatus.ACTIONED, reviewer_id))
            await uow.commit()
            return closed

    async def _require_reporter(self, human_proof: str | None) -> int | None:
        """Return the reporter's account, or None for a signed-out visitor who passed the human check."""
        actor = self._actor
        if not isinstance(actor, AnonymousActor):
            reporter_id = actor.require_account_id()
            await self.permissions.require(actor, REPORT_SUBMIT)
            return reporter_id
        if self._human_check is None:
            raise AuthenticationError
        await self.permissions.require(actor, REPORT_SUBMIT)
        if human_proof is None or not await self._human_check.passes(human_proof):
            raise ValidationError(tr(t"reports-human-check-failed = Show that you're a person, or sign in to report."))
        return None

    async def _file(self, report: CatalogueReport) -> int:
        async with self._uow_factory() as uow:
            report_id = await uow.catalogue_reports.file(report)
            await uow.commit()
            return report_id

    async def _maintains(self, build_id: int) -> bool:
        build = await self.builds.get(build_id)
        return build is not None and build.is_maintainer(self._actor.linked_account_id)


def _clean(note: str | None) -> str | None:
    note = (note or "").strip() or None
    if note is not None and len(note) > 2000:
        raise ValidationError(tr(t"reports-note-length = Keep the note under 2000 characters."))
    return note
