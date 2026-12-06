"""Assigned tag names and aliases match through the real projection and search queries."""

from functools import partial

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, AnonymousActor
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.builds.models import Door, OtherBuild
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.standings import StandingOutcome
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape
from squid.core.records.infrastructure.release_timelines import replace_release_timelines
from squid.core.records.models import (
    MaterializationSource,
    RecordDefinition,
    RulesRevision,
)
from squid.core.records.timeline_models import TimelineTitle
from squid.core.search.application import SearchService
from squid.core.search.application.results import BuildSearchHit, SearchPage
from squid.core.search.domain import SearchRequest, SearchScope, SearchSort
from squid.core.search.domain.text import normalize_text
from squid.core.search.infrastructure.projection import SearchProjectionWorker
from squid.core.search.models import SearchDocument, SearchProjectionQueueItem, SearchValue
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAlias, TagAssignment, TagDefinition, TagRelation, TagSlug
from tests.support.build_edits import build_edit_session
from tests.support.public_builds import public_builds
from tests.support.record_categories import stored_category


async def _refresh(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions.begin() as session:
        while True:
            succeeded, failed = await SearchProjectionWorker(session).process_batch(
                context=ActingContext.worker("test-worker")
            )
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
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory),
        builds=public_builds(partial(SqlAlchemyUnitOfWork, migrated_session_factory)),
    )
    page = await service.search(
        SearchRequest("observerless", scope=SearchScope.BUILDS, group_by_build=True),
        context=ActingContext.direct(AnonymousActor()),
    )
    assert _ids(page) == {target_id, textual_id}
    target = next(hit for hit in page.hits if hit.source_id == str(target_id))
    assert isinstance(target, BuildSearchHit)
    assert "No Observers" in target.tags
    assert "Observerless" not in target.tags
    assert "Unapproved Feature" not in target.tags
    assert any("full_text" in match.branches for match in target.matches)

    for query in (
        "restriction:observerless",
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
        page = await service.search(
            SearchRequest(query, scope=SearchScope.BUILDS, group_by_build=True),
            context=ActingContext.direct(AnonymousActor()),
        )
        assert _ids(page) == {target_id}, query
        assert page.total == 1

    for query in ('"pocket sized"', "laced"):
        page = await service.search(
            SearchRequest(query, scope=SearchScope.BUILDS), context=ActingContext.direct(AnonymousActor())
        )
        assert _ids(page) == {target_id}, query

    for query in ("NOT restriction:observerless", "NOT restriction:observerless AND NOT pattern:laced"):
        assert _ids(
            await service.search(
                SearchRequest(query, scope=SearchScope.BUILDS), context=ActingContext.direct(AnonymousActor())
            )
        ) == {textual_id}

    for query in ("ghostkeyword", "restriction:ghostkeyword", "tag:ghostkeyword", "restriction:observers"):
        assert (
            _ids(
                await service.search(
                    SearchRequest(query, scope=SearchScope.BUILDS), context=ActingContext.direct(AnonymousActor())
                )
            )
            == set()
        ), query

    sorted_page = await service.search(
        SearchRequest("restriction:observerless", scope=SearchScope.BUILDS, sort=SearchSort("created_at")),
        context=ActingContext.direct(AnonymousActor()),
    )
    assert _ids(sorted_page) == {target_id}
    metadata = await service.search(
        SearchRequest("restriction:observerless", scope=SearchScope.METADATA),
        context=ActingContext.direct(AnonymousActor()),
    )
    assert [hit.title for hit in metadata.hits if hit.resource_kind == "metadata"] == ["No Observers"]


async def test_alias_addition_rename_and_removal_refresh_assigned_builds(
    migrated_session_factory: async_sessionmaker[AsyncSession], catalogue: tuple[int, int, int]
) -> None:
    target_id, _, tag_id = catalogue
    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory),
        builds=public_builds(partial(SqlAlchemyUnitOfWork, migrated_session_factory)),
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
                assert _ids(
                    await service.search(
                        SearchRequest(query, scope=SearchScope.BUILDS), context=ActingContext.direct(AnonymousActor())
                    )
                ) == {target_id}
        if old is not None:
            assert (
                _ids(
                    await service.search(
                        SearchRequest(f'restriction:"{old}"', scope=SearchScope.BUILDS),
                        context=ActingContext.direct(AnonymousActor()),
                    )
                )
                == set()
            )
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


async def test_migration_requeues_existing_builds_and_tag_metadata(
    migrated_session_factory: async_sessionmaker[AsyncSession], catalogue: tuple[int, int, int]
) -> None:
    target_id, textual_id, tag_id = catalogue
    revision = ScriptDirectory.from_config(Config(toml_file="pyproject.toml")).get_revision("f9a3b5c1d746")
    assert revision is not None

    def requeue(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.upgrade()

    async with migrated_session_factory.begin() as session:
        connection = await session.connection()
        await connection.run_sync(requeue)
        queued = set(
            (
                await session.execute(
                    select(SearchProjectionQueueItem.resource_kind, SearchProjectionQueueItem.source_key)
                )
            ).all()
        )
        assert {("build", str(target_id)), ("build", str(textual_id)), ("metadata", f"tag:{tag_id}")} <= queued
    await _refresh(migrated_session_factory)
    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory),
        builds=public_builds(partial(SqlAlchemyUnitOfWork, migrated_session_factory)),
    )
    assert _ids(
        await service.search(
            SearchRequest("restriction:observerless", scope=SearchScope.BUILDS),
            context=ActingContext.direct(AnonymousActor()),
        )
    ) == {target_id}


async def test_record_category_filters_match_without_holders_and_refresh_aliases(
    migrated_session_factory: async_sessionmaker[AsyncSession], catalogue: tuple[int, int, int]
) -> None:
    _, _, restriction_id = catalogue
    async with migrated_session_factory.begin() as session:
        pattern_id = await session.scalar(select(TagDefinition.id).where(TagDefinition.stable_key == "search-1"))
        assert pattern_id is not None
        rules = RulesRevision(
            rules_source_digest="search-record-categories", ranking_version="1", title_format_version="1"
        )
        session.add(rules)
        await session.flush()
        result_ids: list[str] = []
        for kind, categories in (
            (
                BuildKind.DOOR,
                (
                    CategoryIdentity(DoorShape("2x3", "Trapdoor", (pattern_id,)), (restriction_id,)),
                    CategoryIdentity(DoorShape("2x4x2", "Door")),
                ),
            ),
            (BuildKind.EXTENDER, (CategoryIdentity(ExtenderShape(4, "Horizontal", type_names=("Double",))),)),
        ):
            for category in categories:
                record = TimelineTitle(
                    build_kind=kind,
                    edition="Java",
                    base_title=RecordCriterion.SMALLEST,
                    category_id=await stored_category(session, category),
                    fingerprint=b"",
                )
                session.add(record)
                await session.flush()
                definition = RecordDefinition(
                    record_id=record.id,
                    rules_revision_id=rules.id,
                    first_line="Smallest",
                    inline_name="Smallest",
                    materialization_source=MaterializationSource.EAGER,
                )
                session.add(definition)
                await session.flush()
                result_ids.append(f"record:{record.id}")
            # A current all-time standing without holders, as for a category whose entrants all have gaps.
            periods = [
                ReleasePeriod(category, RecordCriterion.SMALLEST, None, None, None, StandingOutcome(), current=True)
                for category in categories
            ]
            await replace_release_timelines(session, kind, periods)
    await _refresh(migrated_session_factory)

    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory),
        builds=public_builds(partial(SqlAlchemyUnitOfWork, migrated_session_factory)),
    )

    async def matches(query: str) -> set[str]:
        page = await service.search(
            SearchRequest(query, scope=SearchScope.RECORDS), context=ActingContext.direct(AnonymousActor())
        )
        return {hit.source_id for hit in page.hits}

    door, thick_door, extender = result_ids
    assert await matches("door_width:2 door_height:[3 TO 4]") == {door, thick_door}
    assert await matches("door_depth:1 orientation:trapdoor type:laced restriction:observerless") == {door}
    assert await matches("door_height>=4 OR restriction:observerless") == {door, thick_door}
    assert await matches("door_depth:2 type:regular") == {thick_door}
    assert await matches("orientation:horizontal extender_length>=4 type:double") == {extender}

    async with migrated_session_factory.begin() as session:
        await session.execute(
            update(TagAlias)
            .where(TagAlias.tag_id == restriction_id, TagAlias.alias == "Observerless")
            .values(alias="Detector Free", normalized_alias="detector free")
        )
    await _refresh(migrated_session_factory)
    assert await matches('restriction:"detector free"') == {door}
    assert await matches("restriction:observerless") == set()


async def test_catalogue_listing_filters_by_tag_id_and_slug(
    migrated_session_factory: async_sessionmaker[AsyncSession], catalogue: tuple[int, int, int]
) -> None:
    target_id, _, tag_id = catalogue
    async with migrated_session_factory() as session:
        slug = await session.scalar(select(TagSlug.slug).where(TagSlug.tag_id == tag_id))
    assert slug is not None

    async def listed(filters: BuildListFilters) -> list[int]:
        async with SqlAlchemyUnitOfWork(migrated_session_factory) as uow:
            builds = await uow.builds.list_page(
                statuses=frozenset({BuildStatus.APPROVED}), filters=filters, page_size=10
            )
        return [build.id for build in builds.items]

    assert await listed(BuildListFilters(tag_ids=(tag_id,))) == [target_id]
    assert await listed(BuildListFilters(tag_slugs=(slug,))) == [target_id]
    assert await listed(BuildListFilters(tag_ids=(tag_id,), tag_slugs=("missing",))) == []


async def test_expandable_filters_include_subtypes(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        expandable, finite, infinite = (
            TagDefinition(
                stable_key=key,
                display_name=name,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=TagSemanticKind.RESTRICTION,
                restriction_type="wiring-placement",
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )
            for key, name in (
                ("expandable", "Expandable"),
                ("finitely_expandable", "Finitely Expandable"),
                ("infinitely_expandable", "Infinitely Expandable"),
            )
        )
        expandable.aliases.append(TagAlias(alias="Variable Opening", normalized_alias="variable opening"))
        specialized = TagDefinition(
            stable_key="specialized_expansion",
            display_name="Specialized Expansion",
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.RESTRICTION,
            restriction_type="wiring-placement",
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        account = Account()
        session.add_all([expandable, finite, infinite, specialized, account])
        await session.flush()
        session.add_all(
            [
                TagRelation(source_tag_id=finite.id, relation_kind="is_a", target_tag_id=expandable.id),
                TagRelation(source_tag_id=infinite.id, relation_kind="is_a", target_tag_id=expandable.id),
                TagRelation(source_tag_id=specialized.id, relation_kind="is_a", target_tag_id=finite.id),
                TagRelation(source_tag_id=infinite.id, relation_kind="implies", target_tag_id=finite.id),
            ]
        )

        builds = [
            Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=4,
                door_height=4,
                tags=[TagAssignment(tag)],
            )
            for tag in (expandable, finite, infinite, specialized)
        ]
        session.add_all(builds)
        await session.flush()
        generic_build, finite_build, infinite_build, specialized_build = (build.id for build in builds)
        expandable_id, expandable_slug = expandable.id, expandable.slug
        finite_id, infinite_slug = finite.id, infinite.slug

    async def listed(filters: BuildListFilters) -> set[int]:
        async with SqlAlchemyUnitOfWork(sessions) as uow:
            page = await uow.builds.list_page(statuses=frozenset({BuildStatus.APPROVED}), filters=filters, page_size=10)
            assert page.total == len(page.items)
            return {build.id for build in page.items}

    all_expandable = {generic_build, finite_build, infinite_build, specialized_build}
    assert await listed(BuildListFilters(tag_ids=(expandable_id,))) == all_expandable
    assert await listed(BuildListFilters(tag_slugs=(expandable_slug,))) == all_expandable
    assert await listed(BuildListFilters(tag_ids=(finite_id,))) == {finite_build, specialized_build}
    assert await listed(BuildListFilters(tag_ids=(expandable_id,), tag_slugs=(infinite_slug,))) == {infinite_build}

    await _refresh(sessions)
    factory = partial(SqlAlchemyUnitOfWork, sessions)
    service = SearchService(uow_factory=factory, builds=public_builds(factory))
    context = ActingContext.direct(AnonymousActor())
    for query, expected in (
        ("tag:expandable", all_expandable),
        ('restriction:"variable opening"', all_expandable),
        ('tag:"finitely expandable"', {finite_build, specialized_build}),
        ('tag:expandable tag:"infinitely expandable"', {infinite_build}),
        ("NOT tag:expandable", set()),
    ):
        page = await service.search(SearchRequest(query, scope=SearchScope.BUILDS), context=context)
        assert _ids(page) == expected
        if query == "tag:expandable":
            infinite_hit = next(hit for hit in page.hits if hit.source_id == str(infinite_build))
            assert isinstance(infinite_hit, BuildSearchHit)
            assert infinite_hit.tags == ("Infinitely Expandable",)
            assert [(match.field, match.text) for match in infinite_hit.evidence.matches] == [("tag", "expandable")]
