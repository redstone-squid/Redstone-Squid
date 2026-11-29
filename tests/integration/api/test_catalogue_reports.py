from functools import partial
from unittest.mock import create_autospec

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application import BuildQueryService
from squid.core.errors import NotFoundError
from squid.core.permissions.application import PermissionService
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application import PublicRecordQueryService
from squid.core.review_queues import CatalogueReports


async def test_submitted_report_stays_pending_until_resolved(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, verification_code_pepper="test-pepper")
    async with factory() as uow:
        account = await uow.accounts.create()
        await uow.commit()
    builds = create_autospec(BuildQueryService, instance=True)
    reports = CatalogueReports(
        factory,
        PermissionService(uow_factory=factory),
        builds,
        create_autospec(PublicRecordQueryService, instance=True),
    )
    context = ActingContext.direct(UserActor(account_id=account.id, is_bot_owner=True))
    report_id = await reports.submit("build", 42, "  Wrong size  ", context=context)
    builds.get_public.assert_awaited_once_with(42, context=context)
    (report,) = await reports.pending(0, 10, context=context)
    assert (report.id, report.reason, report.reporter_id) == (report_id, "Wrong size", account.id)
    await reports.resolve(report_id, context=context)
    assert await reports.pending(0, 10, context=context) == []
    with pytest.raises(NotFoundError):
        await reports.resolve(report_id, context=context)
