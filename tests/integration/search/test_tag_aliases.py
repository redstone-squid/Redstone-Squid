"""Assigned tag names and aliases match through the real projection and search queries."""

from functools import partial

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.builds.models import OtherBuild
from squid.core.search.application import SearchService
from squid.core.search.application.results import BuildSearchHit, SearchPage
from squid.core.search.domain import SearchRequest, SearchScope, SearchSort
from squid.core.search.domain.text import normalize_text
from squid.core.search.infrastructure.projection import SearchProjectionWorker
from squid.core.search.models import SearchDocument, SearchProjectionQueueItem, SearchValue
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAlias, TagAssignment, TagDefinition, TagSlug, TagTranslation
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.public_builds import public_builds


async def _refresh(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions.begin() as session:
        while True:
            succeeded, failed = await SearchProjectionWorker(session).process_batch()
            assert failed == 0
            if succeeded == 0:
                break


@pytest.fixture
async def catalogue(migrated_session_factory: async_sessionmaker[AsyncSession]) -> tuple[int, int, int]:
    async with build_edit_session(migrated_session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        definitions = [
            TagDefinition(
                stable_key=f"search-{index}",
                display_name=name,
                semantic_kind=kind,
                authority=TagAuthority.OFFICIAL,
                restriction_type="component" if kind is TagSemanticKind.RESTRICTION else None,
                value_type=TagValueType.NONE,
                moderation_status=status,
                aliases=[TagAlias(alias=alias, normalized_alias=alias.casefold())],
            )
            for index, (name, alias, kind, status) in enumerate(
                (
                    ("No Observers", "Observerless", TagSemanticKind.RESTRICTION, TagModerationStatus.APPROVED),
                    ("Full Lacing", "Laced", TagSemanticKind.PATTERN, TagModerationStatus.APPROVED),
                    ("Compact", "Pocket Sized", TagSemanticKind.SHOWCASE, TagModerationStatus.APPROVED),
                    ("Unapproved Feature", "Ghostkeyword", TagSemanticKind.RESTRICTION, TagModerationStatus.PENDING),
                )
            )
        ]
        definitions[0].translations.append(TagTranslation(locale="zh-CN", label="无侦测器"))
        session.add_all(definitions)
        await session.flush()
        target = OtherBuild(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            submission_time=Instant.now(),
            edited_time=Instant.now(),
            tags=[TagAssignment(definition) for definition in definitions],
        )
        # A description mentioning an alias must not satisfy an explicit restriction filter.
        textual = OtherBuild(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            submission_time=Instant.now(),
            edited_time=Instant.now(),
            description="observerless",
        )
        session.add_all([target, textual])
        await session.flush()
        identifiers = target.id, textual.id, definitions[0].id
    await _refresh(migrated_session_factory)
    return identifiers


def _ids(page: SearchPage) -> set[int]:
    return {int(hit.source_id) for hit in page.hits}


async def test_keyword_aliases_and_exact_filters_keep_display_names(
    migrated_session_factory: async_sessionmaker[AsyncSession], catalogue: tuple[int, int, int]
) -> None:
    target_id, textual_id, _ = catalogue
    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        builds=public_builds(partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)),
    )
    page = await service.search(SearchRequest("observerless", scope=SearchScope.BUILDS, group_by_build=True))
    assert _ids(page) == {target_id, textual_id}
    target = next(hit for hit in page.hits if hit.source_id == str(target_id))
    assert isinstance(target, BuildSearchHit)
    assert "No Observers" in target.tags
    assert "Observerless" not in target.tags
    assert "Unapproved Feature" not in target.tags
    assert any("full_text" in match.branches for match in target.matches)

    for query in (
        "restriction:observerless",
        "restriction:无侦测器",
        'restriction:"  NO   OBSERVERS  "',
        'restriction:"  OBSERVERLESS  "',
        'tag:"No Observers"',
        "tag:observerless",
        "pattern:laced",
        "type:LACED",
        'tag:"pocket   SIZED"',
        "restriction:observerless AND pattern:laced",
        "restriction:observerless OR pattern:missing",
    ):
        page = await service.search(SearchRequest(query, scope=SearchScope.BUILDS, group_by_build=True))
        assert _ids(page) == {target_id}, query
        assert page.total == 1

    for query in ('"pocket sized"', "laced"):
        page = await service.search(SearchRequest(query, scope=SearchScope.BUILDS))
        assert _ids(page) == {target_id}, query

    for query in ("NOT restriction:observerless", "NOT restriction:observerless AND NOT pattern:laced"):
        assert _ids(await service.search(SearchRequest(query, scope=SearchScope.BUILDS))) == {textual_id}

    for query in ("ghostkeyword", "restriction:ghostkeyword", "tag:ghostkeyword", "restriction:observers"):
        assert _ids(await service.search(SearchRequest(query, scope=SearchScope.BUILDS))) == set(), query

    sorted_page = await service.search(
        SearchRequest("restriction:observerless", scope=SearchScope.BUILDS, sort=SearchSort("created_at"))
    )
    assert _ids(sorted_page) == {target_id}
    for query in ("restriction:observerless", "restriction:无侦测器"):
        metadata = await service.search(SearchRequest(query, scope=SearchScope.METADATA))
        assert [hit.title for hit in metadata.hits if hit.resource_kind == "metadata"] == ["No Observers"]


async def test_alias_addition_rename_and_removal_refresh_assigned_builds(
    migrated_session_factory: async_sessionmaker[AsyncSession], catalogue: tuple[int, int, int]
) -> None:
    target_id, _, tag_id = catalogue
    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        builds=public_builds(partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)),
    )
    async with migrated_session_factory.begin() as session:
        definition = await session.get(TagDefinition, tag_id)
        assert definition is not None
        session.add(
            TagAlias(
                alias="Detector Free",
                normalized_alias="detector free",
                definition=definition,
            )
        )
    for old, new in ((None, "Detector Free"), ("Detector Free", "Sensor Free"), ("Sensor Free", None)):
        if old is not None:
            async with migrated_session_factory.begin() as session:
                predicate = (TagAlias.tag_id == tag_id) & (TagAlias.alias == old)
                if new is None:
                    await session.execute(delete(TagAlias).where(predicate))
                else:
                    await session.execute(
                        update(TagAlias).where(predicate).values(alias=new, normalized_alias=new.casefold())
                    )
        async with migrated_session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count())
                    .select_from(SearchProjectionQueueItem)
                    .where(
                        SearchProjectionQueueItem.resource_kind == "build",
                        SearchProjectionQueueItem.source_key == str(target_id),
                    )
                )
                == 1
            )
        await _refresh(migrated_session_factory)
        if new is not None:
            for query in (f'"{new}"', f'restriction:"{new}"'):
                assert _ids(await service.search(SearchRequest(query, scope=SearchScope.BUILDS))) == {target_id}
        if old is not None:
            assert _ids(await service.search(SearchRequest(f'restriction:"{old}"', scope=SearchScope.BUILDS))) == set()
            # Check the indexed values too: bare text could still find the renamed synonym.
            async with migrated_session_factory() as session:
                stale = await session.scalar(
                    select(func.count())
                    .select_from(SearchValue)
                    .join(SearchDocument, SearchDocument.id == SearchValue.document_id)
                    .where(
                        SearchDocument.resource_kind == "build",
                        SearchDocument.source_key == str(target_id),
                        SearchValue.normalized_text == normalize_text(old),
                    )
                )
                assert stale == 0


async def test_catalogue_listing_filters_by_tag_id_and_slug(
    migrated_session_factory: async_sessionmaker[AsyncSession], catalogue: tuple[int, int, int]
) -> None:
    target_id, _, tag_id = catalogue
    async with migrated_session_factory() as session:
        slug = await session.scalar(select(TagSlug.slug).where(TagSlug.tag_id == tag_id))
    assert slug is not None

    async def listed(filters: BuildListFilters) -> list[int]:
        async with SqlAlchemyUnitOfWork(migrated_session_factory, TEST_WORKER) as uow:
            builds = await uow.build_queries.list_page(
                statuses=frozenset({BuildStatus.APPROVED}), filters=filters, page_size=10
            )
        return [build.id for build in builds.items]

    assert await listed(BuildListFilters(tag_ids=(tag_id,))) == [target_id]
    assert await listed(BuildListFilters(tag_slugs=(slug,))) == [target_id]
    assert await listed(BuildListFilters(tag_ids=(tag_id,), tag_slugs=("missing",))) == []
