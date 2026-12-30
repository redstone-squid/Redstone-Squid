from functools import partial
from unittest.mock import create_autospec

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, BuildStatusEdit
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import OtherBuild
from squid.core.conversations.domain import EventKind, Subject
from squid.core.conversations.reasons import ReasonChoice
from squid.core.edits.application import EditRunner
from squid.core.errors import AuthenticationError, AuthorizationError, NotFoundError, ValidationError
from squid.core.pagination import FIRST_PAGE
from squid.core.permissions.application import PermissionService
from squid.core.records.application.queries import PublicRecordQueryService
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.errors import RecordNotFoundError
from squid.core.records.timeline_models import Record
from squid.core.reports.application import CatalogueReports, HumanCheck
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER, edit_executor
from tests.support.record_categories import stored_category


async def test_reports_group_by_build_and_kind_until_resolved(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    async with factory() as uow:
        maintainer, member, staff = [await uow.accounts.create() for _ in range(3)]
        await uow.commit()
    build = OtherBuild(submission_status=BuildStatus.APPROVED, submitter_account_id=maintainer.id, ai_generated=False)
    await transact(factory, lambda uow: uow.builds.save(build), commit=True)
    builds = create_autospec(BuildQueryService, instance=True)
    builds.get_public.return_value = build
    builds.get.return_value = build
    reports = partial(
        CatalogueReports,
        factory,
        PermissionService(uow_factory=factory),
        builds,
        create_autospec(PublicRecordQueryService),
        create_autospec(EditRunner),
    )

    def as_(account_id: int, *, owner: bool = False) -> ActingContext:
        return ActingContext.direct(UserActor(account_id=account_id, is_bot_owner=owner))

    first = await reports(actor=as_(member.id).effective).submit(build.id, ReportKind.INCORRECT_DATA, note="Wrong size")
    again = await reports(actor=as_(member.id).effective).submit(build.id, ReportKind.INCORRECT_DATA, note=" 3x3 ")
    assert again == first
    await reports(actor=as_(staff.id).effective).submit(build.id, ReportKind.INCORRECT_DATA, note="Slower")
    await reports(actor=as_(member.id).effective).submit(
        build.id, ReportKind.WRONG_CATEGORY, category=BuildKind.EXTENDER
    )

    builds.get_many.return_value = [build]
    cases = (await reports(actor=as_(staff.id, owner=True).effective).open_cases(FIRST_PAGE, 10)).items
    assert [(c.group.kind, [r.note for r in c.group.reports]) for c in cases] == [
        (ReportKind.INCORRECT_DATA, ["3x3", "Slower"]),
        (ReportKind.WRONG_CATEGORY, [None]),
    ]
    builds.get_many.reset_mock()
    inbox = reports(actor=as_(staff.id, owner=True).effective)
    case, more = await inbox.inbox_case(0)
    assert case is not None
    assert case.group.kind == ReportKind.INCORRECT_DATA
    assert more
    builds.get_many.assert_awaited_once_with([build.id])
    case, more = await inbox.inbox_case(1)
    assert case is not None
    assert case.group.kind == ReportKind.WRONG_CATEGORY
    assert not more
    reporters = [cases[0].reporter(r) for r in cases[0].group.reports]
    assert [account.id if account else None for account in reporters] == [member.id, staff.id]

    # Maintainers settle data reports on their builds; moving it between categories is for moderators.
    with pytest.raises(AuthorizationError):
        await reports(actor=as_(maintainer.id).effective).resolve_build(
            build.id, ReportKind.WRONG_CATEGORY, ReportStatus.ACTIONED
        )
    closed = await reports(actor=as_(maintainer.id).effective).resolve_build(
        build.id, ReportKind.INCORRECT_DATA, ReportStatus.ACTIONED
    )
    assert {r.reporter_id for r in closed} == {member.id, staff.id}
    assert [r.kind for r in await reports(actor=as_(maintainer.id).effective).open_for_build(build.id)] == [
        ReportKind.WRONG_CATEGORY
    ]
    with pytest.raises(NotFoundError):
        await reports(actor=as_(staff.id, owner=True).effective).resolve_build(
            build.id, ReportKind.INCORRECT_DATA, ReportStatus.DISMISSED
        )


async def test_signed_out_visitors_report_after_the_human_check(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    async with factory() as uow:
        submitter = await uow.accounts.create()
        await uow.commit()
    build = OtherBuild(submission_status=BuildStatus.APPROVED, submitter_account_id=submitter.id, ai_generated=False)
    await transact(factory, lambda uow: uow.builds.save(build), commit=True)
    builds = create_autospec(BuildQueryService, instance=True)
    builds.get_public.return_value = build
    human_check = create_autospec(HumanCheck, instance=True)
    human_check.passes.side_effect = lambda token: token == "person"
    signed_out = ActingContext.direct(AnonymousActor())

    def reports(check: HumanCheck | None) -> partial[CatalogueReports]:
        return partial(
            CatalogueReports,
            factory,
            PermissionService(uow_factory=factory),
            builds,
            create_autospec(PublicRecordQueryService),
            create_autospec(EditRunner),
            check,
        )

    with pytest.raises(AuthenticationError):
        await reports(None)(actor=signed_out.effective).submit(build.id, ReportKind.INVALID, human_proof="person")
    with pytest.raises(ValidationError):
        await reports(human_check)(actor=signed_out.effective).submit(
            build.id, ReportKind.INVALID, human_proof="script"
        )
    # Nothing ties one visitor's reports together, so each is filed anew.
    first = await reports(human_check)(actor=signed_out.effective).submit(
        build.id, ReportKind.INVALID, human_proof="person"
    )
    second = await reports(human_check)(actor=signed_out.effective).submit(
        build.id, ReportKind.INVALID, human_proof="person"
    )
    assert first != second

    builds.get_many.return_value = [build]
    cases = (
        await reports(human_check)(actor=UserActor(account_id=submitter.id, is_bot_owner=True)).open_cases(
            FIRST_PAGE, 10
        )
    ).items
    assert [[case.reporter(r) for r in case.group.reports] for case in cases] == [[None, None]]


async def test_taking_a_build_down_rejects_it_and_closes_its_reports(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    async with factory() as uow:
        maintainer, member, moderator = [await uow.accounts.create() for _ in range(3)]
        await uow.commit()
    build = OtherBuild(submission_status=BuildStatus.APPROVED, submitter_account_id=maintainer.id, ai_generated=False)
    await transact(factory, lambda uow: uow.builds.save(build), commit=True)
    permissions = PermissionService(uow_factory=factory)
    builds = create_autospec(BuildQueryService, instance=True)
    builds.get_public.return_value = build
    edits = edit_executor(factory, {BUILD_STATUS_EDIT: BuildStatusEdit(permissions)})

    def reports(actor: UserActor) -> CatalogueReports:
        records = create_autospec(PublicRecordQueryService)
        return CatalogueReports(factory, permissions, builds, records, edits(actor=actor), actor=actor)

    member_actor = UserActor(account_id=member.id)
    await reports(member_actor).submit(build.id, ReportKind.INVALID)
    await reports(member_actor).submit(build.id, ReportKind.INCORRECT_DATA, note="Not 2x2")

    await reports(UserActor(account_id=moderator.id, is_bot_owner=True)).take_down(
        build.id, [ReasonChoice(code="not_a_build")], "A meme"
    )

    async with migrated_session_factory() as session:
        settled = (await session.scalars(select(CatalogueReport))).all()
    assert {(r.kind, r.status, r.reviewer_id) for r in settled} == {
        (ReportKind.INVALID, ReportStatus.ACTIONED, moderator.id),
        (ReportKind.INCORRECT_DATA, ReportStatus.ACTIONED, moderator.id),
    }
    async with factory() as uow:
        stored = await uow.builds.get(build.id)
        timeline = await uow.conversations.timeline(Subject(build.id), staff=False, as_staff=False)
    assert stored is not None
    assert stored.submission_status is BuildStatus.REJECTED
    [entry] = timeline.entries
    assert (entry.event, entry.body, entry.reasons) == (
        EventKind.REJECTED,
        "A meme",
        (ReasonChoice(code="not_a_build"),),
    )


async def test_record_reports_name_another_build_and_only_moderators_close_them(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    async with factory() as uow:
        member, moderator = [await uow.accounts.create() for _ in range(2)]
        await uow.commit()
    async with migrated_session_factory.begin() as session:
        title = Record(
            criterion=RecordCriterion.FASTEST,
            build_kind=BuildKind.DOOR,
            edition="Java",
            category_id=await stored_category(session, CategoryIdentity(DoorShape("2x2", "Door"))),
            fingerprint=b"",
        )
        session.add(title)
    records = create_autospec(PublicRecordQueryService, instance=True)
    detail = object()
    records.get.side_effect = lambda record_id: detail if record_id == title.id else None
    builds = create_autospec(BuildQueryService, instance=True)
    builds.get_many.return_value = []
    reports = partial(
        CatalogueReports, factory, PermissionService(uow_factory=factory), builds, records, create_autospec(EditRunner)
    )
    as_member = ActingContext.direct(UserActor(account_id=member.id))
    as_moderator = ActingContext.direct(UserActor(account_id=moderator.id, is_bot_owner=True))

    with pytest.raises(ValidationError):
        await reports(actor=as_member.effective).submit_for_record(title.id, "  ")
    with pytest.raises(RecordNotFoundError):
        await reports(actor=as_member.effective).submit_for_record(title.id + 1, "Mine")
    first = await reports(actor=as_member.effective).submit_for_record(title.id, "https://example.com/door")
    again = await reports(actor=as_member.effective).submit_for_record(
        title.id, "An unsubmitted 0.4s door on my server"
    )
    assert again == first

    [case] = (await reports(actor=as_moderator.effective).open_cases(FIRST_PAGE, 10)).items
    assert (case.build, case.record, case.group.kind) == (None, detail, ReportKind.BETTER_BUILD)
    assert [r.note for r in case.group.reports] == ["An unsubmitted 0.4s door on my server"]

    with pytest.raises(AuthorizationError):
        await reports(actor=as_member.effective).resolve_record(title.id, ReportStatus.DISMISSED)
    closed = await reports(actor=as_moderator.effective).resolve_record(title.id, ReportStatus.ACTIONED)
    assert [r.id for r in closed] == [first]
    assert (await reports(actor=as_moderator.effective).open_cases(FIRST_PAGE, 10)).items == ()
