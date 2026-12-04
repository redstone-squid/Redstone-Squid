from functools import partial
from unittest.mock import create_autospec

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, BuildStatusEdit
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.models import OtherBuild
from squid.core.edits.application import EditExecutor, EditRunner
from squid.core.errors import AuthorizationError, NotFoundError, ValidationError
from squid.core.permissions.application import PermissionService
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.reports.application import CatalogueReports
from squid.core.reports.domain import ReportKind, ReportStatus
from tests.support.build_edits import transact_build_edit as transact


async def test_reports_group_by_build_and_kind_until_resolved(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, verification_code_pepper="test-pepper")
    async with factory() as uow:
        maintainer, member, staff = [await uow.accounts.create() for _ in range(3)]
        await uow.commit()
    build = OtherBuild(submission_status=BuildStatus.APPROVED, submitter_account_id=maintainer.id, ai_generated=False)
    await transact(factory, lambda uow: uow.builds.save(build), commit=True)
    builds = create_autospec(BuildQueryService, instance=True)
    builds.get_public.return_value = build
    builds.get.return_value = build
    reports = CatalogueReports(factory, PermissionService(uow_factory=factory), builds, create_autospec(EditRunner))

    def as_(account_id: int, *, owner: bool = False) -> ActingContext:
        return ActingContext.direct(UserActor(account_id=account_id, is_bot_owner=owner))

    first = await reports.submit(build.id, ReportKind.INCORRECT_DATA, note="Wrong size", context=as_(member.id))
    again = await reports.submit(build.id, ReportKind.INCORRECT_DATA, note=" 3x3 ", context=as_(member.id))
    assert again == first
    await reports.submit(build.id, ReportKind.INCORRECT_DATA, note="Slower", context=as_(staff.id))
    await reports.submit(build.id, ReportKind.WRONG_CATEGORY, category=BuildCategory.EXTENDER, context=as_(member.id))

    builds.get_many.return_value = [build]
    cases = await reports.open_cases(0, 10, context=as_(staff.id, owner=True))
    assert [(c.group.kind, [r.note for r in c.group.reports]) for c in cases] == [
        (ReportKind.INCORRECT_DATA, ["3x3", "Slower"]),
        (ReportKind.WRONG_CATEGORY, [None]),
    ]
    reporters = [cases[0].reporter(r) for r in cases[0].group.reports]
    assert [account.id if account else None for account in reporters] == [member.id, staff.id]

    # Maintainers settle data reports on their builds; moving it between categories is for moderators.
    with pytest.raises(AuthorizationError):
        await reports.resolve(build.id, ReportKind.WRONG_CATEGORY, ReportStatus.ACTIONED, context=as_(maintainer.id))
    closed = await reports.resolve(
        build.id, ReportKind.INCORRECT_DATA, ReportStatus.ACTIONED, context=as_(maintainer.id)
    )
    assert {r.reporter_id for r in closed} == {member.id, staff.id}
    assert [r.kind for r in await reports.open_for_build(build.id, context=as_(maintainer.id))] == [
        ReportKind.WRONG_CATEGORY
    ]
    with pytest.raises(NotFoundError):
        await reports.resolve(
            build.id, ReportKind.INCORRECT_DATA, ReportStatus.DISMISSED, context=as_(staff.id, owner=True)
        )


@pytest.mark.parametrize(
    ("kind", "note", "category"),
    [
        (ReportKind.INCORRECT_DATA, "  ", None),
        (ReportKind.WRONG_CATEGORY, None, BuildCategory.OTHER),
        (ReportKind.WRONG_CATEGORY, None, None),
        (ReportKind.INVALID, None, BuildCategory.DOOR),
    ],
)
async def test_reports_need_the_details_their_kind_asks_for(
    kind: ReportKind, note: str | None, category: BuildCategory | None
) -> None:
    builds = create_autospec(BuildQueryService, instance=True)
    builds.get_public.return_value = OtherBuild(ai_generated=False)
    permissions = create_autospec(PermissionService, instance=True)
    reports = CatalogueReports(create_autospec(SqlAlchemyUnitOfWork), permissions, builds, create_autospec(EditRunner))
    with pytest.raises(ValidationError):
        await reports.submit(
            1, kind, note=note, category=category, context=ActingContext.direct(UserActor(account_id=1))
        )


async def test_taking_a_build_down_rejects_it_and_closes_its_reports(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, verification_code_pepper="test-pepper")
    async with factory() as uow:
        maintainer, member, moderator = [await uow.accounts.create() for _ in range(3)]
        await uow.commit()
    build = OtherBuild(submission_status=BuildStatus.APPROVED, submitter_account_id=maintainer.id, ai_generated=False)
    await transact(factory, lambda uow: uow.builds.save(build), commit=True)
    permissions = PermissionService(uow_factory=factory)
    builds = create_autospec(BuildQueryService, instance=True)
    builds.get_public.return_value = build
    edits = EditExecutor(factory, {BUILD_STATUS_EDIT: BuildStatusEdit(permissions)})
    reports = CatalogueReports(factory, permissions, builds, edits)
    member_context = ActingContext.direct(UserActor(account_id=member.id))
    await reports.submit(build.id, ReportKind.INVALID, context=member_context)
    await reports.submit(build.id, ReportKind.INCORRECT_DATA, note="Not 2x2", context=member_context)

    moderator_context = ActingContext.direct(UserActor(account_id=moderator.id, is_bot_owner=True))
    closed = await reports.take_down(build.id, "A meme", context=moderator_context)

    assert {(r.kind, r.status) for r in closed} == {
        (ReportKind.INVALID, ReportStatus.ACTIONED),
        (ReportKind.INCORRECT_DATA, ReportStatus.ACTIONED),
    }
    async with factory() as uow:
        stored = await uow.builds.get_by_id(build.id)
    assert stored is not None
    assert stored.submission_status is BuildStatus.REJECTED
