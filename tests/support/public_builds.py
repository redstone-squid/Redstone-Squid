"""Public build summary readers for services that attach holder cards."""

from collections.abc import Sequence
from typing import override
from unittest.mock import Mock

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.builds.application.queries import BuildAccess, BuildQueryService, PublicBuildSummary
from squid.core.builds.models import Build
from squid.core.permissions.application.services import PermissionService
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.database import TEST_WORKER


class NoPublicBuilds:
    """A catalogue in which no build is public."""

    async def get_public_summaries(
        self, build_ids: Sequence[int], *, include_record_counts: bool = True
    ) -> Sequence[PublicBuildSummary]:
        return ()


class BuildQueryFake(BuildQueryService):
    """Answer access checks from the whole builds a fake's `get` and `get_public` return."""

    @override
    async def iterations(self, build: Build) -> tuple[tuple[int, ...], tuple[()]]:
        return (), ()

    @override
    async def get_access(self, build_id: int) -> BuildAccess | None:
        build = await self.get(build_id)
        if build is None:
            return None
        assert build.submission_status is not None
        assert build.submitter_account_id is not None
        return BuildAccess(build.id, build.submission_status, build.submitter_account_id)

    @override
    async def require_public(self, build_id: int) -> None:
        await self.get_public(build_id)


def public_builds(uow_factory: UnitOfWorkFactory[SqlAlchemyUnitOfWork]) -> BuildQueryService:
    """Read summaries from the database; semantic build search is never used."""
    return BuildQueryService(
        Mock(), PermissionService(uow_factory=uow_factory), uow_factory=uow_factory, actor=TEST_WORKER.effective
    )
