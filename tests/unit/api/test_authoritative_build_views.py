"""Authoritative build collection views: moderation status and submitter ownership."""

from dataclasses import dataclass, replace
from typing import NamedTuple, override

import pytest

from squid.api.security import ANONYMOUS, UNBOUNDED, Caller
from squid.api.v1.builds import list_builds
from squid.api.v1.schemas.builds import BuildStatusFilter
from squid.core.actors import Actor
from squid.core.builds.application import BuildListSort, BuildQueryService
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import ANY_DOOR_OPENING, EMPTY_BUILD_FILTERS, BuildListFilters, BuildStatus
from squid.core.builds.models import Build, Door
from squid.core.errors import AuthenticationError
from squid.core.pagination import FIRST_PAGE, Page, PageCursor, PageSelector, offset_page
from squid.core.pagination import PageAnchor as ResultPageAnchor
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.domain import CheckMode, Decision, PermissionCheck, PermissionNode, Reason
from squid.core.permissions.domain.models import RolePermissionSubject

ACCOUNT = Caller(kind="account", subject="account:1", nodes=UNBOUNDED, account_id=1)


@dataclass(frozen=True)
class ListPageCall:
    statuses: frozenset[BuildStatus]
    submitter_account_id: int | None
    sort: BuildListSort
    selector: PageSelector
    page_size: int


class BuildQueryRecorder(BuildQueryService):
    """Record visibility filters and paginate supplied rows without applying those filters."""

    def __init__(self, builds: list[Build]) -> None:
        self.builds = builds
        self.calls: list[ListPageCall] = []

    @override
    async def list_summaries(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        submitter_account_id: int | None = None,
        sort: BuildListSort = BuildListSort.ID,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 20,
    ) -> Page[PublicBuildSummary]:
        self.calls.append(ListPageCall(statuses, submitter_account_id, sort, selector, page_size))
        summaries = [PublicBuildSummary.from_build(build) for build in self.builds]
        if selector.offset or not summaries:
            return offset_page(summaries, offset=selector.offset, page_size=page_size)
        items = tuple(summaries[:page_size])
        last, first = (PageCursor(sort, build.id, build.id) for build in (items[-1], items[0]))
        backward = selector.cursor is not None and selector.cursor.backward
        return Page(
            items,
            len(self.builds),
            next=ResultPageAnchor(cursor=last) if len(self.builds) > page_size or backward else None,
            prev=ResultPageAnchor(cursor=replace(first, backward=True)) if selector.cursor is not None else None,
        )


class PermissionRecorder(PermissionService):
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed
        self.calls: list[tuple[Actor | RolePermissionSubject, PermissionNode | str]] = []

    @override
    async def check(
        self,
        subject: Actor | RolePermissionSubject,
        *nodes: PermissionNode | str,
        uow: PermissionUnitOfWork | None = None,
        mode: CheckMode = "all",
    ) -> PermissionCheck:
        self.calls.extend((subject, node) for node in nodes)
        return PermissionCheck(
            tuple(Decision(str(node), allowed=self.allowed, reason=Reason.DEFAULT) for node in nodes), mode=mode
        )


class Fakes(NamedTuple):
    """The concrete service subclasses an authoritative build route drives."""

    build_queries: BuildQueryRecorder
    permissions: PermissionRecorder


def persisted_build(build_id: int, status: BuildStatus = BuildStatus.PENDING) -> Build:
    return Door(
        id=build_id,
        submitter_account_id=123,
        submission_status=status,
        versions=["1.21"],
        door_width=2,
        door_height=2,
        patterns=["Regular"],
        orientation="Door",
    )


def fakes(*, builds: list[Build] | None = None, is_admin: bool = False) -> Fakes:
    """Build concrete service subclasses for authoritative build routes."""
    return Fakes(BuildQueryRecorder(builds or []), PermissionRecorder(is_admin))


@pytest.mark.asyncio
async def test_pending_view_requires_an_authenticated_human() -> None:
    graph = fakes()

    with pytest.raises(AuthenticationError):
        await list_builds.fn(
            graph.build_queries,
            graph.permissions,
            ANONYMOUS,
            ANY_DOOR_OPENING,
            EMPTY_BUILD_FILTERS,
            status=[BuildStatusFilter.PENDING],
        )

    assert graph.build_queries.calls == []


@pytest.mark.asyncio
async def test_administrator_reads_the_pending_queue() -> None:
    graph = fakes(builds=[persisted_build(9)], is_admin=True)

    response = await list_builds.fn(
        graph.build_queries,
        graph.permissions,
        ACCOUNT,
        ANY_DOOR_OPENING,
        EMPTY_BUILD_FILTERS,
        status=[BuildStatusFilter.PENDING],
    )

    assert graph.build_queries.calls[-1].statuses == frozenset({BuildStatus.PENDING})
    assert [item.id for item in response.content.items] == [9]
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.asyncio
async def test_a_cursor_pages_a_named_sort() -> None:
    graph = fakes(is_admin=True)
    cursor = PageCursor("newest", None, 9)

    await list_builds.fn(
        graph.build_queries,
        graph.permissions,
        ACCOUNT,
        ANY_DOOR_OPENING,
        EMPTY_BUILD_FILTERS,
        sort=BuildListSort.NEWEST,
        cursor=cursor.encode(),
    )

    call = graph.build_queries.calls[-1]
    assert call.sort is BuildListSort.NEWEST
    assert call.selector == PageSelector(cursor=cursor)


@pytest.mark.asyncio
async def test_submitters_see_their_own_builds_in_every_status() -> None:
    graph = fakes(builds=[persisted_build(5), persisted_build(4, BuildStatus.REJECTED)])

    page = (
        await list_builds.fn(
            graph.build_queries, graph.permissions, ACCOUNT, ANY_DOOR_OPENING, EMPTY_BUILD_FILTERS, submitted_by="me"
        )
    ).content

    call = graph.build_queries.calls[-1]
    assert call.statuses == frozenset(BuildStatus)
    assert call.submitter_account_id == 1
    assert [item.id for item in page.items] == [5, 4]
    assert graph.permissions.calls == []
