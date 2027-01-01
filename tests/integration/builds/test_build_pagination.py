"""Build paging by cursor preserves display order and agrees with count and offset queries."""

from collections.abc import Sequence
from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.application.queries import BuildListSort
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.builds.models import Build, Door, Extender, OtherBuild
from squid.core.pagination import FIRST_PAGE, Page, PageAnchor, PageSelector
from squid.core.search.domain import FieldValue
from squid.core.search.infrastructure.documents import SearchProjection
from squid.core.search.infrastructure.projection import SearchProjectionRepository
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER

pytestmark = pytest.mark.asyncio

_CONFIRMED = frozenset({BuildStatus.APPROVED})


async def seed(session_factory: async_sessionmaker[AsyncSession], count: int) -> list[int]:
    """Persist *count* confirmed builds and return their identifiers in creation order."""
    async with build_edit_session(session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        account_id = account.id

    repository = partial(SqlAlchemyUnitOfWork, session_factory, TEST_WORKER)
    identifiers: list[int] = []
    for _ in range(count):
        build = OtherBuild(
            submission_status=BuildStatus.APPROVED,
            submitter_account_id=account_id,
            ai_generated=False,
        )
        await transact(
            repository,
            lambda uow, build=build: uow.builds.save(build),
            commit=True,
        )
        assert build.id is not None
        identifiers.append(build.id)
    return identifiers


async def page(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    *,
    selector: PageSelector = FIRST_PAGE,
    page_size: int = 2,
    sort: BuildListSort = BuildListSort.ID,
) -> Page[Build]:
    return await transact(
        repository,
        lambda uow: uow.build_queries.list_page(statuses=_CONFIRMED, sort=sort, selector=selector, page_size=page_size),
    )


def ids(page: Page[Build]) -> list[int]:
    # ORM identity columns may still be None before flush.
    return [build.id for build in page.items if build.id is not None]  # pyright: ignore[reportUnnecessaryComparison]


def follow(anchor: PageAnchor | None) -> PageSelector:
    assert anchor is not None
    return anchor.selector()


async def test_going_back_returns_the_previous_page_in_display_order(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    identifiers = await seed(migrated_session_factory, 5)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    newest_first = list(reversed(identifiers))

    first = await page(repository)
    second = await page(repository, selector=follow(first.next))
    back = await page(repository, selector=follow(second.prev))

    assert ids(second) == newest_first[2:4]
    assert ids(back) == ids(first) == newest_first[:2]
    assert back.prev is None


async def set_widths(
    session_factory: async_sessionmaker[AsyncSession], identifiers: Sequence[int], widths: Sequence[int | None]
) -> None:
    async with (
        SqlAlchemyUnitOfWork(session_factory, TEST_WORKER) as uow,
        uow.builds.editing(actor="test", source="test"),
    ):
        for build_id, width in zip(identifiers, widths, strict=True):
            build = await uow.builds.get_for_update(build_id)
            assert build is not None
            build.width, build.height, build.depth = width, 2, 4
        await uow.commit()


async def test_volume_order_places_tied_builds_before_unknown_dimensions(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    identifiers = await seed(migrated_session_factory, 4)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await set_widths(migrated_session_factory, identifiers, (3, None, 2, 2))

    ordered = await page(repository, sort=BuildListSort.SMALLEST_VOLUME, page_size=4)

    assert ids(ordered) == [identifiers[2], identifiers[3], identifiers[0], identifiers[1]]


async def test_orders_by_a_kinds_own_measurements_put_builds_without_them_last(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with build_edit_session(migrated_session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        facts = {"submission_status": BuildStatus.APPROVED, "submitter_account_id": account.id}
        slow = Extender(**facts, extension_length=12, extension_time=40)
        quick = Extender(**facts, extension_length=3, extension_time=8)
        door = Door(**facts, normal_opening_time=4, normal_closing_time=9)
        closes_fast = Door(**facts, normal_opening_time=6, normal_closing_time=5)
        session.add_all([slow, quick, door, closes_fast])
        await session.flush()
        names = {slow.id: "slow", quick.id: "quick", door.id: "door", closes_fast.id: "closes fast"}
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    async def first(sort: BuildListSort) -> list[str]:
        # The two others lack the measurement. Following the cursor crosses into them.
        known = await page(repository, sort=sort)
        assert len(ids(await page(repository, sort=sort, selector=follow(known.next)))) == 2
        return [names[id_] for id_ in ids(known)]

    assert await first(BuildListSort.LONGEST_EXTENSION) == ["slow", "quick"]
    assert await first(BuildListSort.FASTEST_EXTENSION) == ["quick", "slow"]
    assert await first(BuildListSort.FASTEST_OPEN) == ["door", "closes fast"]
    assert await first(BuildListSort.FASTEST_CLOSE) == ["closes fast", "door"]


async def test_a_cursor_survives_its_boundary_row_leaving_the_listing(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    identifiers = await seed(migrated_session_factory, 4)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    first = await page(repository, sort=BuildListSort.NEWEST)
    async with (
        SqlAlchemyUnitOfWork(migrated_session_factory, TEST_WORKER) as uow,
        uow.builds.editing(actor="test", source="test"),
    ):
        boundary = await uow.builds.get_for_update(ids(first)[-1])
        assert boundary is not None
        boundary.submission_status = BuildStatus.PENDING
        await uow.commit()

    second = await page(repository, selector=follow(first.next), sort=BuildListSort.NEWEST)

    assert ids(second) == list(reversed(identifiers))[2:]


async def test_relevance_puts_builds_matching_more_of_the_search_first(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    exact, every_word, newest = await seed(migrated_session_factory, 3)
    titles = {
        exact: "Full Seamless 3x3 Door",
        every_word: "Full Seamless Flush 3x3 Glass Door",
        newest: "Quart Seamless 3x3 Door",
    }
    async with migrated_session_factory.begin() as session:
        for build_id, title in titles.items():
            await SearchProjectionRepository(session).replace(
                SearchProjection("build", str(build_id), title, status="approved", values=(FieldValue("title", title),))
            )
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    async def search(selector: PageSelector = FIRST_PAGE) -> Page[Build]:
        return await transact(
            repository,
            lambda uow: uow.build_queries.list_page(
                statuses=_CONFIRMED,
                filters=BuildListFilters(query="full seamless 3x3 door", lenient_query=True),
                sort=BuildListSort.RELEVANCE,
                selector=selector,
                page_size=2,
            ),
        )

    first = await search()
    second = await search(follow(first.next))

    assert ids(first) + ids(second) == [exact, every_word, newest]
