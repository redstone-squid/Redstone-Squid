"""Public record lists filter, sort and page current results, with holder facts attached."""

from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

import anyio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account, CreatorAlias
from squid.core.actors import ActingContext, AnonymousActor
from squid.core.builds.domain import (
    AttachmentKind,
    BuildListFilters,
    BuildStatus,
    DoorOpeningFilter,
    StoredDoorOrientation,
)
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.version_spec import EditionSpec, VersionSpec
from squid.core.builds.models import BuildCredit, BuildLink, Door
from squid.core.filters import MatchMode, SetMatchMode
from squid.core.i18n import localization_for
from squid.core.pagination import PageSelector
from squid.core.records.application import RecordComputationService
from squid.core.records.application.metrics import MetricUnit, RecordMetric
from squid.core.records.application.read_models import (
    DoorOpeningSize,
    ListedRecord,
    RecordFilterOption,
    RecordGrouping,
    RecordHolderChangeKind,
    RecordListFilters,
    RecordListSort,
    RecordPage,
    RecordVariant,
    RecordVariants,
)
from squid.core.records.application.results import RecordStatus
from squid.core.records.domain import RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.categories import DoorShape
from squid.core.records.timeline_models import TimelineOutcomeBuild
from squid.core.schematics.models import BuildSchematic, SchematicFile
from squid.core.tags.domain import RecordOperator, TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition, TagRelation, TagTranslation
from squid_i18n import localization_scope
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER


async def test_listing_filters_sorts_and_reports_holder_facts(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()

        def door(size: int, year: int) -> Door:
            return Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=size,
                door_height=size,
                width=4,
                height=4,
                depth=size,
                normal_opening_time=10,
                completion_at=Instant(datetime(year, 1, 1, tzinfo=UTC)),
            )

        small, large = door(2, 2020), door(3, 2021)
        pattern = TagDefinition(
            stable_key="woven",
            display_name="Woven",
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.PATTERN,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        pattern.translations.append(TagTranslation(locale="zh-CN", label="编织"))
        small.tags.append(TagAssignment(pattern))
        session.add_all([pattern, small, large])
        await session.flush()
        ancestors = [
            TagDefinition(
                stable_key=key,
                display_name=key.title(),
                authority=TagAuthority.OFFICIAL,
                semantic_kind=TagSemanticKind.PATTERN,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )
            for key in ("textile", "decorated")
        ]
        session.add_all(ancestors)
        await session.flush()
        textile, decorated = ancestors
        session.add_all(
            [
                TagRelation(source_tag_id=pattern.id, relation_kind="is_a", target_tag_id=textile.id),
                TagRelation(source_tag_id=textile.id, relation_kind="is_a", target_tag_id=decorated.id),
            ]
        )
        small_id = small.id

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))

    async with factory() as uow:
        records = uow.record_queries
        assert await records.pattern_holders((pattern.id,)) == {pattern.id: [small_id]}
        glossary = await uow.tags.get(pattern.id)
        assert glossary is not None
        assert glossary.build_count == 1
        matching = (
            await records.list_published_records(filters=RecordListFilters(tag_slugs=(pattern.slug,)), page_size=1)
        ).total
        assert matching > 0
        assert glossary.broader_ids == [textile.id]
        for ancestor in ancestors:
            entry = await uow.tags.get(ancestor.id)
            assert entry is not None
            assert entry.build_count == 1
            inherited = await records.list_published_records(
                filters=RecordListFilters(tag_ids=(ancestor.id,)), page_size=1
            )
            assert inherited.total == matching
            if ancestor.id == decorated.id:
                assert [tag.id for tag in entry.narrower_tags] == [textile.id]
        # Suggestions offer each title once, by the ID its record page uses.
        suggested = await uow.suggestions.record_titles("", limit=100)
        listed = [listed.record for listed in (await records.list_published_records(page_size=100)).items]
        assert sorted(int(record_id) for record_id, _ in suggested) == sorted(r.record_id for r in listed)
        one = await records.list_published_records(
            filters=RecordListFilters(record_ids=(listed[0].record_id,)), page_size=5
        )
        assert [row.record.record_id for row in one.items] == [listed[0].record_id]
        smallest = RecordListFilters(criteria=(RecordCriterion.SMALLEST,), version_scope=RecordVersionShortcut.ALL_TIME)
        assert (await records.list_published_records(filters=smallest, page_size=1)).total == 2
        catalogue = await records.list_published_records(sort=RecordListSort.CATALOGUE, filters=smallest, page_size=2)
        for offset, row in enumerate(catalogue.items):
            assert await records.catalogue_offset(row.record.record_id, filters=smallest) == offset
        assert await records.catalogue_offset(-1, filters=smallest) is None
        bounded = replace(smallest, measurements=(("volume", 32, 32), ("opening_time", 10, 10)))
        assert (await records.list_published_records(filters=bounded, page_size=1)).total == 1
        unbounded = replace(bounded, measurements=(("retraction_time", 0, None),))
        assert (await records.list_published_records(filters=unbounded, page_size=1)).total == 0
        by_title = await records.list_published_records(sort=RecordListSort.TITLE, filters=smallest, page_size=1)
        (first,) = (listed.record for listed in by_title.items)
        assert by_title.next is not None
        (second,) = (
            listed.record
            for listed in (
                await records.list_published_records(
                    selector=by_title.next.selector(), sort=RecordListSort.TITLE, filters=smallest, page_size=5
                )
            ).items
        )
        assert first.name.inline.lower() < second.name.inline.lower()
        two = next(record for record in (first, second) if record.holder_build_ids == (small_id,))
        with localization_scope(localization_for("zh-CN")):
            translated = [
                listed.record for listed in (await records.list_published_records(filters=smallest, page_size=5)).items
            ]
            assert {r.record_id for r in translated} == {first.record_id, second.record_id}
            assert any("编织" in record.name.inline for record in translated)
            build = await uow.builds.get(small_id)
            assert build is not None
            assert "编织" in build.catalogue_name.inline
            (summary,) = await uow.build_queries.get_public_summaries([small_id])
            assert summary.catalogue_name == build.catalogue_name
            assert all("最小" in r.name.inline and "门" in r.name.inline for r in translated)
        assert isinstance(two.category.shape, DoorShape)
        assert two.category.shape.size == "2x2"
        assert two.holder_since == datetime(2020, 1, 1, tzinfo=UTC)
        assert two.metrics["volume"] == RecordMetric(32, MetricUnit.BLOCKS, "32 blocks")
        assert two.metrics["opening_time"].value == 10
        assert two.status is RecordStatus.RESOLVED

        everything = (await records.list_published_records(filters=RecordListFilters(), page_size=1)).total
        assert (
            await records.list_published_records(
                filters=RecordListFilters(statuses=(RecordStatus.RESOLVED,)), page_size=1
            )
        ).total == (everything)
        assert (
            await records.list_published_records(
                filters=RecordListFilters(build_kinds=(BuildKind.EXTENDER,)), page_size=1
            )
        ).total == 0
        assert (
            await records.list_published_records(filters=RecordListFilters(tag_slugs=("no-such-tag",)), page_size=1)
        ).total == 0
        assert (
            await records.list_published_records(filters=RecordListFilters(tag_ids=(2**40,)), page_size=1)
        ).total == 0
        all_statuses = RecordListFilters(statuses=(RecordStatus.RESOLVED, RecordStatus.UNRESOLVED))
        page = await records.list_published_records(filters=all_statuses, page_size=1)
        assert page.total == everything
        recent = (
            await records.list_published_records(sort=RecordListSort.RECENTLY_CHANGED, page_size=everything)
        ).items
        changed = [listed.record.changed_at for listed in recent]
        assert None not in changed
        assert changed == sorted(changed, reverse=True)  # type: ignore[type-var]

        all_time = RecordListFilters(version_scope=RecordVersionShortcut.ALL_TIME)

        async def grouped(filters: RecordListFilters, page_size: int = 50) -> RecordPage[ListedRecord]:
            return await records.list_published_records(
                selector=PageSelector(offset=0),
                sort=RecordListSort.CATALOGUE,
                filters=filters,
                page_size=page_size,
                group_by=RecordGrouping.CATEGORY,
            )

        # A category's records share a page however small the page is.
        categories = await grouped(all_time, page_size=1)
        assert categories.pages == 2
        assert categories.next is not None
        assert {listed.record.category_id for listed in categories.items} == {two.category_id}
        criteria = [listed.record.criterion for listed in categories.items]
        assert len(criteria) > 1
        assert criteria == sorted(criteria, key=list(RecordCriterion).index)
        while True:
            indexed, failed = await uow.search_projection.process_batch(limit=100)
            assert failed == 0
            if indexed < 100:
                break
        search = replace(all_time, query="Woven criterion:smallest")
        assert [listed.record.record_id for listed in (await grouped(search)).items] == [two.record_id]
        conflict = replace(search, criteria=(RecordCriterion.FASTEST,))
        assert (await grouped(conflict)).total == 0
        three = replace(all_time, door_opening=DoorOpeningFilter.parse("3x1-3"))
        sized = (await grouped(three)).items[0]
        sized_shape = sized.record.category.shape
        assert isinstance(sized_shape, DoorShape)
        assert sized_shape.size == "3x3"
        assert sized_shape.opening == (3, 3, 1)
        choices = await records.record_category_choices(filters=three)
        assert choices.openings == ("2x2", "3x3", "nxn")
        assert RecordCriterion.SMALLEST in choices.criteria
        combined = replace(three, criteria=(RecordCriterion.SMALLEST, RecordCriterion.FIRST))
        assert {listed.record.criterion for listed in (await grouped(combined)).items} == set(combined.criteria)
        # The criterion filter narrows what is listed but not the criteria on offer.
        only_first = await records.record_category_choices(filters=replace(three, criteria=(RecordCriterion.FIRST,)))
        assert only_first.criteria == choices.criteria
        square = replace(all_time, door_opening=DoorOpeningFilter.parse("2+x2+x1, square"))
        assert len({listed.record.category_id for listed in (await grouped(square)).items}) == 2
        wide = replace(all_time, door_opening=DoorOpeningFilter.parse("wide"))
        assert (await grouped(wide)).total == 0
        assert (await records.list_published_records(filters=wide, page_size=1)).total == 0

        tagged = replace(smallest, tag_slugs=(pattern.slug,))
        assert [listed.record.record_id for listed in (await grouped(tagged)).items] == [two.record_id]
        tagged_choices = await records.record_category_choices(filters=tagged)
        assert tagged_choices.openings == ("2x2", "nxn")
        assert tagged_choices.patterns == (RecordFilterOption(pattern.slug, "Woven"),)

        # A title shares its all-time record's ID.
        result = await records.get_in_scope(two.record_id, RecordVersionShortcut.ALL_TIME)
        assert result is not None
        assert result.holder_build_ids == (small_id,)
        # Follows key releases without leading zeros, so lookups do too.
        assert await records.get_in_scope(two.record_id, "01") is None
        (period,) = result.history
        assert period.build_ids == (small_id,)
        assert period.held_until is None
        assert period.metrics == two.metrics
        criteria = await records.list_criteria(two.record_id)
        assert {tab.criterion for tab in criteria} >= {
            RecordCriterion.SMALLEST,
            RecordCriterion.FASTEST,
            RecordCriterion.FIRST,
        }
        assert all("2x2" in tab.catalogue_name.formal.first_line for tab in criteria)
        appeared = await records.list_holder_changes(filters=all_time, limit=5)
        assert appeared
        for change in appeared:
            expected = (
                RecordHolderChangeKind.JOINED_FRONTIER
                if change.criterion is RecordCriterion.FRONTIER
                else RecordHolderChangeKind.NEW
            )
            assert change.kind is expected
        assert all(change.previous_holder_build_ids == () for change in appeared)

    async with build_edit_session(sessions) as session:
        faster = door(2, 2022)
        faster.normal_opening_time = 5
        tag = await session.get(TagDefinition, pattern.id)
        assert tag is not None
        faster.tags.append(TagAssignment(tag))
        session.add(faster)
        await session.flush()
        faster_id = faster.id
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))

    async with factory() as uow:
        changes = await uow.record_queries.list_holder_changes(filters=all_time, limit=10)
    fastest = next(change for change in changes if change.criterion is RecordCriterion.FASTEST)
    assert fastest.kind is RecordHolderChangeKind.BROKEN
    assert (fastest.previous_holder_build_ids, fastest.holder_build_ids) == ((small_id,), (faster_id,))
    assert (fastest.previous_metrics["opening_time"].value, fastest.metrics["opening_time"].value) == (10, 5)
    assert all(change.holder_build_ids != change.previous_holder_build_ids for change in changes)


async def test_exact_tag_sets_and_orientation_select_one_category_per_size(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A showcase row asks for one category; supersets and other orientations must stay out."""
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)

        def tag(name: str, kind: TagSemanticKind) -> TagDefinition:
            return TagDefinition(
                stable_key=name.casefold().replace(" ", "_"),
                display_name=name,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=kind,
                restriction_type="component" if kind is TagSemanticKind.RESTRICTION else None,
                record_operator=RecordOperator.PRESENT if kind is TagSemanticKind.RESTRICTION else None,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )

        regular = tag("Regular", TagSemanticKind.PATTERN)
        no_slime = tag("No Slime", TagSemanticKind.RESTRICTION)
        no_observers = tag("No Observers", TagSemanticKind.RESTRICTION)
        trapdoor = tag("Full Trapdoor", TagSemanticKind.RESTRICTION)
        session.add_all([regular, no_slime, no_observers, trapdoor])
        await session.flush()

        def door(size: int, orientation: StoredDoorOrientation, *tags: TagDefinition) -> Door:
            build = Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation=orientation,
                door_width=size,
                door_height=size,
                width=4,
                height=4,
                depth=size,
                normal_opening_time=10,
            )
            build.tags.extend(TagAssignment(definition) for definition in tags)
            return build

        builds = {
            "exact": door(2, "Door", regular, no_slime),
            "superset": door(3, "Door", regular, no_slime, no_observers),
            "trapdoor": door(4, "Skydoor", regular, no_slime, trapdoor),
        }
        session.add_all(builds.values())
        await session.flush()
        ids = {name: build.id for name, build in builds.items()}

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))

    async def categories(filters: RecordListFilters) -> set[tuple[str, tuple[int, ...]]]:
        """The inline category names, each with its smallest record's holders."""
        async with factory() as uow:
            page = await uow.record_queries.list_published_records(
                filters=replace(
                    filters, criteria=(RecordCriterion.SMALLEST,), version_scope=RecordVersionShortcut.ALL_TIME
                ),
                page_size=20,
            )
        return {(record.record.name.inline, record.record.holder_build_ids) for record in page.items}

    # The 3x3 door also holds the plain No Slime category, since it meets each subset of its restrictions.
    exact_regular = RecordListFilters(
        pattern_slugs=(regular.slug,),
        pattern_match=SetMatchMode.EXACT,
        restriction_slugs=(no_slime.slug,),
        restriction_match=SetMatchMode.EXACT,
    )
    exact = await categories(exact_regular)
    assert {holders for _, holders in exact} == {(ids["exact"],), (ids["superset"],), (ids["trapdoor"],)}
    assert not any("Observers" in name for name, _ in exact)
    loose = await categories(RecordListFilters(pattern_slugs=(regular.slug,), restriction_slugs=(no_slime.slug,)))
    assert exact < loose
    patternless = replace(exact_regular, door_orientations=("Door",), pattern_slugs=())
    assert {holders for _, holders in await categories(patternless)} == set()
    observers = RecordListFilters(restriction_slugs=(no_observers.slug,), restriction_match=SetMatchMode.ANY)
    assert {holders for _, holders in await categories(observers)} == {(ids["superset"],)}
    smallest = replace(exact_regular, criteria=(RecordCriterion.SMALLEST,))
    async with factory() as uow:
        doors, trapdoors = await uow.record_queries.overview_rows(
            [
                replace(smallest, door_orientations=("Door",)),
                replace(smallest, door_orientations=("Trapdoor",)),
            ]
        )
    assert [item.record.holder_build_ids for item in doors] == [(ids["exact"],), (ids["superset"],)]
    assert [item.record.holder_build_ids for item in trapdoors] == [(ids["trapdoor"],)]


async def test_restriction_match_modes_follow_tiers(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Any and all accept a stronger tier of a chosen restriction; exact takes the restrictions as tagged."""
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)

        def tag(name: str, kind: TagSemanticKind) -> TagDefinition:
            return TagDefinition(
                stable_key=name.casefold().replace(" ", "_"),
                display_name=name,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=kind,
                restriction_type="component" if kind is TagSemanticKind.RESTRICTION else None,
                record_operator=RecordOperator.PRESENT if kind is TagSemanticKind.RESTRICTION else None,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )

        regular = tag("Regular", TagSemanticKind.PATTERN)
        semi, full = (
            tag("Semi Seamless", TagSemanticKind.RESTRICTION),
            tag("Full Seamless", TagSemanticKind.RESTRICTION),
        )
        session.add_all([regular, semi, full])
        await session.flush()
        session.add(TagRelation(source_tag_id=full.id, relation_kind="is_a", target_tag_id=semi.id))

        def door(size: int, *tags: TagDefinition) -> Door:
            build = Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=size,
                door_height=size,
                width=4,
                height=4,
                depth=size,
                normal_opening_time=10,
            )
            build.tags.extend(TagAssignment(definition) for definition in tags)
            return build

        builds = {"full": door(2, regular, full), "semi": door(3, regular, semi), "plain": door(4, regular)}
        session.add_all(builds.values())
        await session.flush()
        ids = {name: build.id for name, build in builds.items()}

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))

    async def found(slugs: tuple[str, ...], match: SetMatchMode) -> tuple[set[int], set[int]]:
        """The builds listed and the record holders, among categories with restrictions or exact ones."""
        async with factory() as uow:
            approved = frozenset({BuildStatus.APPROVED})
            listed = await uow.build_queries.list_page(
                statuses=approved,
                filters=BuildListFilters(restriction_slugs=slugs, restriction_match=match),
                page_size=20,
            )
            page = await uow.record_queries.list_published_records(
                filters=RecordListFilters(
                    criteria=(RecordCriterion.SMALLEST,), restriction_slugs=slugs, restriction_match=match
                ),
                page_size=20,
            )
        holders = {build_id for record in page.items for build_id in record.record.holder_build_ids}
        return {build.id for build in listed.items}, holders

    assert await found((semi.slug,), SetMatchMode.ALL) == ({ids["full"], ids["semi"]},) * 2
    # Exact compares the restrictions of the item being listed. The 2x2 door
    # carries only Full Seamless, but also wins the Semi Seamless category.
    assert await found((semi.slug,), SetMatchMode.EXACT) == ({ids["semi"]}, {ids["semi"], ids["full"]})
    assert await found((full.slug, semi.slug), SetMatchMode.ANY) == ({ids["full"], ids["semi"]},) * 2
    assert await found((full.slug, semi.slug), SetMatchMode.ALL) == ({ids["full"]},) * 2
    # Every build also holds its unrestricted category.
    assert await found((), SetMatchMode.EXACT) == ({ids["plain"]}, set(ids.values()))

    async def variants(size: int, *restrictions: TagDefinition) -> RecordVariants:
        """What the smallest record of one category can change to."""
        async with factory() as uow:
            page = await uow.record_queries.list_published_records(
                filters=RecordListFilters(
                    criteria=(RecordCriterion.SMALLEST,),
                    door_opening=DoorOpeningFilter.parse(f"{size}x{size}"),
                    restriction_slugs=tuple(tag.slug for tag in restrictions),
                    restriction_match=SetMatchMode.EXACT,
                ),
                page_size=2,
            )
            (listed,) = page.items
            found = await uow.record_queries.list_variants(listed.record.record_id, RecordVersionShortcut.ALL_TIME)
        assert found is not None
        return found

    def opens(options: tuple[RecordVariant, ...]) -> dict[str, tuple[str | None, bool, tuple[str, ...]]]:
        """Each option's record, whether it is selected, and the restrictions it replaces."""
        return {
            option.name: (
                option.record.catalogue_name.inline if option.record else None,
                option.selected,
                option.replaces,
            )
            for option in options
        }

    from_full = await variants(2, full)
    # Another tier replaces the chosen one, and choosing it again removes it.
    assert opens(from_full.restrictions) == {
        "Full Seamless": ("Smallest 2x2 Door", True, ()),
        "Semi Seamless": ("Smallest Semi Seamless 2x2 Door", False, ("Full Seamless",)),
    }
    assert [(size.name, size.selected) for size in from_full.sizes] == [("2x2", True)]
    from_plain = await variants(4)
    assert [size.name for size in from_plain.sizes] == ["2x2", "3x3", "4x4"]
    assert all(option.record is None for option in from_plain.restrictions)
    assert [(pattern.name, pattern.selected) for pattern in from_plain.patterns] == [("Regular", True)]


async def test_pattern_restriction_showcase_and_creator_filters(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The records page asks for any of several patterns, no restrictions, showcase tags and creators."""
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        alice, bob = CreatorAlias(name="Alice"), CreatorAlias(name="Bob")
        session.add_all([account, alice, bob])

        def tag(name: str, kind: TagSemanticKind) -> TagDefinition:
            return TagDefinition(
                stable_key=name.casefold().replace(" ", "_"),
                display_name=name,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=kind,
                restriction_type="component" if kind is TagSemanticKind.RESTRICTION else None,
                record_operator=RecordOperator.PRESENT if kind is TagSemanticKind.RESTRICTION else None,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )

        full, funnel = tag("Full", TagSemanticKind.PATTERN), tag("Funnel", TagSemanticKind.PATTERN)
        no_slime, silent = tag("Slimeless", TagSemanticKind.RESTRICTION), tag("Silent", TagSemanticKind.SHOWCASE)
        trapdoor = tag("Full Trapdoor", TagSemanticKind.RESTRICTION)
        session.add_all([full, funnel, no_slime, silent, trapdoor])
        await session.flush()

        def door(size: int, orientation: StoredDoorOrientation, creator: CreatorAlias, *tags: TagDefinition) -> Door:
            build = Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation=orientation,
                door_width=size,
                door_height=size,
                width=4,
                height=4,
                depth=size,
                normal_opening_time=10,
                opening_reset_time=size * 4,
            )
            build.tags.extend(TagAssignment(definition) for definition in tags)
            build.build_credits.append(BuildCredit(position=0, name=creator.name, alias_id=creator.id))
            return build

        builds = {
            "full": door(2, "Door", alice, full, silent),
            "funnel": door(3, "Door", bob, funnel, no_slime),
            "trapdoor": door(2, "Skydoor", bob, full, trapdoor),
        }
        builds["trapdoor"].build_credits.append(BuildCredit(position=1, name=alice.name, alias_id=alice.id))
        builds["full"].links.append(BuildLink(url="https://example.com/full.png", media_type="image"))
        builds["full"].links.append(BuildLink(url="https://example.com/render.png", media_type="render"))
        builds["trapdoor"].links.append(BuildLink(url="https://example.com/trapdoor.png", media_type="image"))
        session.add_all(builds.values())
        await session.flush()
        ids = {name: build.id for name, build in builds.items()}

        session.add(SchematicFile(sha256="door", byte_size=1, source_format="schem", object_key="schematics/do/door"))
        await session.flush()
        now = Instant.now()
        for name, visibility in (("full", "reviewer_only"), ("trapdoor", "public_view")):
            session.add(
                BuildSchematic(
                    build_id=ids[name],
                    file_sha256="door",
                    width=1,
                    height=1,
                    length=1,
                    allocated_width=1,
                    allocated_height=1,
                    allocated_length=1,
                    block_count=1,
                    bounding_volume=1,
                    analyzer_version="test-1",
                    analysis_schema_version=1,
                    visibility=visibility,
                    rights_attested_at=now,
                    rights_attested_by_account_id=account.id,
                    published_at=now if visibility == "public_view" else None,
                )
            )

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))
    smallest = RecordListFilters(criteria=(RecordCriterion.SMALLEST,), version_scope=RecordVersionShortcut.ALL_TIME)

    async def holders(filters: RecordListFilters = smallest) -> list[int]:
        """The builds that hold the smallest record of any matching category, sorted."""
        async with factory() as uow:
            page = await uow.record_queries.list_published_records(filters=filters, page_size=20)
        return sorted({build_id for record in page.items for build_id in record.record.holder_build_ids})

    assert await holders() == sorted([ids["full"], ids["funnel"], ids["trapdoor"]])
    assert await holders(replace(smallest, pattern_slugs=(full.slug,))) == [ids["full"], ids["trapdoor"]]
    assert (
        await holders(replace(smallest, pattern_slugs=(full.slug, funnel.slug, "no-such-pattern"))) == await holders()
    )
    assert await holders(replace(smallest, pattern_slugs=("no-such-pattern",))) == []
    assert await holders(replace(smallest, pattern_slugs=(no_slime.slug,))) == []
    assert await holders(replace(smallest, restriction_match=SetMatchMode.EXACT)) == sorted(
        [ids["full"], ids["funnel"], ids["trapdoor"]]
    )
    assert await holders(replace(smallest, tag_slugs=(silent.slug,))) == [ids["full"]]
    assert await holders(replace(smallest, creator_name_ids=(bob.id,))) == sorted([ids["funnel"], ids["trapdoor"]])
    alternatives = replace(smallest, tag_slugs=(silent.slug, "missing"), tag_match=MatchMode.ANY)
    assert await holders(alternatives) == [ids["full"]]
    assert await holders(replace(alternatives, tag_match=MatchMode.ALL)) == []
    both = replace(smallest, creator_name_ids=(alice.id, bob.id))
    assert await holders(both) == await holders()
    assert await holders(replace(both, creator_match=SetMatchMode.ALL)) == [ids["trapdoor"]]

    assert await holders(replace(both, creator_match=SetMatchMode.EXACT)) == [ids["trapdoor"]]
    assert await holders(replace(smallest, creator_name_ids=(alice.id,), creator_match=SetMatchMode.EXACT)) == [
        ids["full"]
    ]
    exact_funnel = replace(smallest, pattern_slugs=(funnel.slug,), pattern_match=SetMatchMode.EXACT)
    assert await holders(exact_funnel) == [ids["funnel"]]
    assert await holders(replace(exact_funnel, pattern_slugs=(funnel.slug, no_slime.slug))) == []

    # A schematic only reviewers can see doesn't count.
    pictured = replace(smallest, attachments=(AttachmentKind.IMAGE,))
    assert await holders(pictured) == sorted([ids["full"], ids["trapdoor"]])
    both_media = (AttachmentKind.IMAGE, AttachmentKind.SCHEMATIC)
    assert await holders(replace(smallest, attachments=both_media)) == [ids["trapdoor"]]
    async with factory() as uow:
        approved = frozenset({BuildStatus.APPROVED})
        assert await uow.build_queries.count(statuses=approved, filters=BuildListFilters(attachments=both_media)) == 1
        record_choices = await uow.record_queries.record_category_choices(filters=pictured)
        build_choices = await uow.build_queries.tag_choices(approved, None, BuildListFilters())
        assert record_choices.attachments == build_choices.attachments == both_media

    # Both listings and their opening suggestions narrow to the same 3x3 door.
    bounds = (("volume", 33, None), ("opening_time", None, 10), ("opening_reset_time", 12, 12))
    matching = replace(smallest, measurements=bounds)
    assert await holders(matching) == [ids["funnel"]]
    async with factory() as uow:
        approved = frozenset({BuildStatus.APPROVED})
        measured = BuildListFilters(measurements=bounds)
        assert await uow.build_queries.count(statuses=approved, filters=measured) == 1
        sizes = {choice.expression for choice in await uow.build_queries.opening_choices(measured)}
        assert "3x3" in sizes
        assert "2x2" not in sizes
        matching_choices = await uow.record_queries.record_category_choices(filters=matching)
        assert "3x3" in matching_choices.openings
        assert "2x2" not in matching_choices.openings

        filters = BuildListFilters(
            door_orientations=("Trapdoor",),
            pattern_slugs=(full.slug,),
            pattern_match=SetMatchMode.EXACT,
            creator_name_ids=(alice.id, bob.id),
            creator_match=SetMatchMode.EXACT,
            restriction_match=SetMatchMode.EXACT,
            door_opening=DoorOpeningFilter.parse("nxn"),
            measurements=(("volume", 32, 32), ("opening_time", 10, 10)),
        )
        assert await uow.build_queries.count(statuses=approved, filters=filters) == 1
        assert (
            await uow.build_queries.count(statuses=approved, filters=replace(filters, creator_name_ids=(bob.id,))) == 0
        )
        assert (
            await uow.build_queries.count(
                statuses=approved, filters=replace(filters, measurements=(("closing_time", 0, None),))
            )
            == 0
        )
        while True:
            indexed, failed = await uow.search_projection.process_batch(limit=100)
            assert failed == 0
            if indexed < 100:
                break
        assert (
            await uow.build_queries.count(statuses=approved, filters=replace(filters, query="orientation:trapdoor"))
            == 1
        )
        # A trapdoor is a skydoor too.
        assert (
            await uow.build_queries.count(statuses=approved, filters=replace(filters, query="orientation:skydoor")) == 1
        )
        openings = await uow.build_queries.opening_choices(filters)
        assert any(choice.expression == "2x2" and choice.builds == 1 for choice in openings)
        choices = await uow.build_queries.tag_choices(approved, None, replace(filters, creator_name_ids=(bob.id,)))
        assert [option.name for option in choices.creators] == ["Bob"]
        assert choices.has_creators
        assert {
            option.name for option in await uow.build_queries.creator_choices(replace(filters, creator_name_ids=()))
        } == {
            "Alice",
            "Bob",
        }
        assert choices.door_orientations == ()
        build_choices = await uow.build_queries.tag_choices(
            frozenset({BuildStatus.APPROVED}), None, BuildListFilters(tag_ids=(full.id,), tag_slugs=(no_slime.slug,))
        )
        assert {o.value: o.builds for o in build_choices.patterns if o.builds} == {funnel.slug: 1}
        assert not next(o for o in build_choices.restrictions if o.value == no_slime.slug).builds
        assert not next(o for o in build_choices.tags if o.value == silent.slug).builds
        alternatives = replace(smallest, tag_ids=(no_slime.id,), tag_match=MatchMode.ANY)
        choices = await uow.record_queries.record_category_choices(filters=alternatives)
        assert RecordFilterOption(silent.slug, "Silent") in choices.tags
        assert {option.value for option in choices.patterns} == {full.slug, funnel.slug}
        trapdoors = replace(smallest, door_orientations=("Trapdoor",))
        choices = await uow.record_queries.record_category_choices(filters=trapdoors)
        assert choices.door_orientations == ("Door", "Skydoor", "Trapdoor")
        assert choices.creators == (RecordFilterOption(str(alice.id), "Alice"), RecordFilterOption(str(bob.id), "Bob"))
        assert choices.tags == ()
        # The creator choices ignore the creator filter.
        bobs = await uow.record_queries.record_category_choices(filters=replace(smallest, creator_name_ids=(bob.id,)))
        assert RecordFilterOption(str(alice.id), "Alice") in bobs.creators
        everything = await uow.record_queries.record_category_choices(filters=smallest)
        assert everything.tags == (RecordFilterOption(silent.slug, "Silent"),)
        assert RecordFilterOption(no_slime.slug, "Slimeless", "component") in everything.restrictions
        one = await uow.record_queries.record_category_choices(filters=replace(smallest, pattern_slugs=(full.slug,)))
        assert {option.value for option in one.patterns} == {full.slug, funnel.slug}
        # Patterns the other filters rule out stay listed, unavailable.
        silent_only = await uow.record_queries.record_category_choices(
            filters=replace(smallest, tag_slugs=(silent.slug,))
        )
        assert {(option.value, option.available) for option in silent_only.patterns} >= {
            (full.slug, True),
            (funnel.slug, False),
        }

    # Give Alice's solo record a second holder credited only to Bob.
    async with sessions.begin() as session:
        outcomes = await session.scalars(
            select(TimelineOutcomeBuild.outcome_id).where(TimelineOutcomeBuild.build_id == ids["full"])
        )
        session.add_all(
            TimelineOutcomeBuild(outcome_id=outcome, build_id=ids["funnel"], tied=False) for outcome in outcomes
        )
    for mode in (SetMatchMode.ALL, SetMatchMode.EXACT):
        assert await holders(replace(both, creator_match=mode)) == [ids["trapdoor"]]


async def test_reclassifying_a_holder_keeps_the_java_record_id(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    computation = partial(RecordComputationService, uow_factory=factory, compute_limiter=anyio.CapacityLimiter(1))
    context = ActingContext.worker("test-worker")
    async with build_edit_session(migrated_session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        doors = [
            Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=2,
                door_height=2,
                width=width,
                height=4,
                depth=2,
            )
            for width in (4, 3)
        ]
        session.add_all(doors)
        await session.flush()
        java_id, bedrock_id = (door.id for door in doors)

    await computation(actor=context.effective).rebuild(kinds=(BuildKind.DOOR,))
    java = RecordListFilters(
        edition="Java", criteria=(RecordCriterion.SMALLEST,), version_scope=RecordVersionShortcut.ALL_TIME
    )
    async with factory() as uow:
        (original,) = [
            listed.record
            for listed in (await uow.record_queries.list_published_records(filters=java, page_size=10)).items
        ]
        assert original.holder_build_ids == (bedrock_id,)

    async with build_edit_session(migrated_session_factory) as session:
        corrected = await session.get(Door, bedrock_id)
        assert corrected is not None
        corrected.version_spec = VersionSpec(bedrock=EditionSpec())
    await computation(actor=context.effective).process_queue()

    async with factory() as uow:
        (current,) = [
            listed.record
            for listed in (await uow.record_queries.list_published_records(filters=java, page_size=10)).items
        ]
        (bedrock,) = (
            listed.record
            for listed in (
                await uow.record_queries.list_published_records(filters=replace(java, edition="Bedrock"), page_size=10)
            ).items
        )
        assert current.record_id == original.record_id
        assert current.holder_build_ids == (java_id,)
        assert bedrock.record_id != current.record_id
        assert bedrock.holder_build_ids == (bedrock_id,)
        assert "Bedrock" in bedrock.name.inline
        changes = await uow.record_queries.list_holder_changes(filters=java, limit=10)
        assert {change.record_id for change in changes} == {original.record_id}


async def test_series_group_sizes_under_one_heading(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        pattern = TagDefinition(
            stable_key="woven",
            display_name="Woven",
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.PATTERN,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        session.add_all([account, pattern])
        await session.flush()

        def door(size: int) -> Door:
            return Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=size,
                door_height=size,
                width=4,
                height=4,
                depth=size,
                normal_opening_time=10,
                completion_at=Instant(datetime(2020, 1, 1, tzinfo=UTC)),
            )

        woven = door(3)
        woven.tags.append(TagAssignment(pattern))
        session.add_all([door(3), door(2), woven])

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))

    async with factory() as uow:
        smallest = RecordListFilters(criteria=(RecordCriterion.SMALLEST,), version_scope=RecordVersionShortcut.ALL_TIME)

        async def series(
            filters: RecordListFilters = smallest,
            *,
            offset: int = 0,
            sort: RecordListSort = RecordListSort.CATALOGUE,
        ) -> RecordPage[ListedRecord]:
            return await uow.record_queries.list_published_records(
                selector=PageSelector(offset=offset),
                sort=sort,
                filters=filters,
                page_size=1,
                group_by=RecordGrouping.SERIES,
            )

        first = await series()
        # The series with the most sizes leads, and a page never splits one.
        assert (first.total, first.pages, first.start) == (3, 2, 0)
        assert first.next is not None
        plain = first.items
        assert [DoorOpeningSize.from_category(listed.record.category) for listed in plain] == [
            DoorOpeningSize(2, 2, 1),
            DoorOpeningSize(3, 3, 1),
        ]
        assert {listed.series_name for listed in plain} == {plain[0].series_name}
        assert "2x2" in plain[0].category_name.inline
        assert "2x2" not in plain[0].series_name.inline
        assert {listed.series_id for listed in plain} == {min(listed.record.category_id for listed in plain)}
        # A series keeps its ID when a filter leaves out its smallest size.
        three = replace(smallest, door_opening=DoorOpeningFilter.parse("3x3"))
        assert plain[0].series_id in {listed.series_id for listed in (await series(three)).items}
        second = await series(offset=1)
        (only,) = second.items
        assert second.start == 2
        assert "Woven" in only.series_name.inline
        recent = await series(sort=RecordListSort.RECENTLY_CHANGED)
        assert len({listed.series_id for listed in recent.items}) == 1
        empty = await series(offset=2)
        assert empty.items == ()
        assert empty.total == first.total
        assert empty.prev is not None
        frontier = replace(smallest, criteria=(RecordCriterion.FRONTIER,))
        (two, three_points) = (await series(frontier)).items
        # Listings skip the rest of the evidence, but series show each size's frontier.
        frontiers = (two.record.result.frontier, three_points.record.result.frontier)
        assert [[p.volume for p in f.points] if f else None for f in frontiers] == [[32], [48]]


async def test_undated_holder_does_not_inherit_the_dated_holders_start(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()

        def door(opening_time: int, completion_at: Instant | None) -> Door:
            return Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=2,
                door_height=2,
                width=4,
                height=4,
                depth=2,
                normal_opening_time=opening_time,
                completion_at=completion_at,
            )

        # History replays only the dated build, so its period stays open after the undated one wins.
        dated, undated = door(10, Instant(datetime(2020, 1, 1, tzinfo=UTC))), door(5, None)
        session.add_all([dated, undated])
        await session.flush()
        undated_id = undated.id

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))

    async with factory() as uow:
        fastest = RecordListFilters(criteria=(RecordCriterion.FASTEST,), version_scope=RecordVersionShortcut.ALL_TIME)
        (record,) = [
            listed.record
            for listed in (await uow.record_queries.list_published_records(filters=fastest, page_size=5)).items
        ]
        assert record.holder_build_ids == (undated_id,)
        assert record.holder_since is None
