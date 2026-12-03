"""Public record lists filter, sort and page current results, with holder facts attached."""

from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.core.accounts.models import Account, CreatorAlias
from squid.core.actors import ActingContext, AnonymousActor
from squid.core.builds.domain import BuildStatus, DoorOpeningFilter, DoorOrientationLiteral, OpeningShape
from squid.core.builds.models import BuildCredit, Door
from squid.core.i18n import localization_for
from squid.core.pagination import PageSelector
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application import RecordComputationService
from squid.core.records.application.metrics import MetricUnit, RecordMetric
from squid.core.records.application.models import (
    ChoiceCount,
    CreatorCount,
    DoorOpeningSize,
    DoorSizeCount,
    GroupedRecordResult,
    RecordHolderChangeKind,
    RecordListFilters,
    RecordListSort,
    RecordStatus,
    TagCount,
)
from squid.core.records.domain import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.records.models import RecordChoiceCache, RecordResult
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition, TagTranslation
from squid_i18n import localization_scope
from tests.support.build_edits import build_edit_session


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
        small_id = small.id

    factory = partial(SqlAlchemyUnitOfWork, sessions)
    await RecordComputationService(uow_factory=factory).rebuild(
        kinds=(BuildKind.DOOR,), context=ActingContext.direct(AnonymousActor())
    )

    async with factory() as uow:
        records = uow.records
        glossary = await uow.tags.get(pattern.id)
        assert glossary is not None
        assert glossary.build_count == 1
        matching = await records.count_published_records(filters=RecordListFilters(tag_slugs=(pattern.slug,)))
        assert matching > 0
        assert glossary.record_count == matching
        smallest = RecordListFilters(
            criteria=(RecordCriterion.SMALLEST,), version_scopes=(RecordVersionShortcut.ALL_TIME,)
        )
        assert await records.count_published_records(filters=smallest) == 2
        by_title = await records.list_published_records(sort=RecordListSort.TITLE, filters=smallest, page_size=1)
        (first,) = by_title.items
        assert by_title.next is not None
        (second,) = (
            await records.list_published_records(
                selector=by_title.next.selector(), sort=RecordListSort.TITLE, filters=smallest, page_size=5
            )
        ).items
        assert first.catalogue_name.inline.lower() < second.catalogue_name.inline.lower()
        two = next(record for record in (first, second) if record.holder_build_ids == (small_id,))
        with localization_scope(localization_for("zh-CN")):
            translated = await records.list_published_records(filters=smallest, page_size=5)
            assert {r.record_id for r in translated.items} == {first.record_id, second.record_id}
            assert any("编织" in record.catalogue_name.inline for record in translated.items)
            build = await uow.builds.get_by_id(small_id)
            assert build is not None
            assert "编织" in build.catalogue_name.inline
            (summary,) = await uow.builds.get_public_summaries([small_id])
            assert summary.catalogue_name == build.catalogue_name
            assert all("最小" in r.catalogue_name.inline and "门" in r.catalogue_name.inline for r in translated.items)
        assert two.category_key.startswith("door:door|2x2|")
        assert two.holder_since == datetime(2020, 1, 1, tzinfo=UTC)
        assert two.metrics["volume"] == RecordMetric(32, MetricUnit.BLOCKS, "32 blocks")
        assert two.metrics["opening_time"].value == 10
        assert two.status is RecordStatus.RESOLVED

        everything = await records.count_published_records(filters=RecordListFilters())
        assert await records.count_published_records(filters=RecordListFilters(statuses=(RecordStatus.RESOLVED,))) == (
            everything
        )
        assert await records.count_published_records(filters=RecordListFilters(build_kinds=(BuildKind.EXTENDER,))) == 0
        assert await records.count_published_records(filters=RecordListFilters(tag_slugs=("no-such-tag",))) == 0
        assert await records.count_published_records(filters=RecordListFilters(tag_ids=(2**40,))) == 0
        incompatible = RecordListFilters(statuses=(RecordStatus.RESOLVED, RecordStatus.UNRESOLVED))
        page = await records.list_published_records(filters=incompatible, page_size=1)
        assert (page.total, page.items) == (0, ())
        recent = (
            await records.list_published_records(sort=RecordListSort.RECENTLY_CHANGED, page_size=everything)
        ).items
        assert [record.computed_at for record in recent] == sorted(
            (record.computed_at for record in recent), reverse=True
        )

        all_time = RecordListFilters(version_scopes=(RecordVersionShortcut.ALL_TIME,))
        categories = await records.list_record_categories(filters=all_time, page_size=1)
        assert categories.total == 2
        assert categories.next is not None
        (first_category,) = categories.items
        assert {record.category_key for record in first_category} == {two.category_key}
        criteria = [record.criterion for record in first_category]
        assert criteria == sorted(criteria, key=list(RecordCriterion).index)
        three = replace(all_time, door_opening=DoorOpeningFilter(min_width=3, max_width=3, max_height=3))
        (sized,) = (await records.list_record_categories(filters=three, page_size=5)).items
        assert sized[0].category_key.startswith("door:door|3x3|")
        assert isinstance(sized[0], GroupedRecordResult)
        assert sized[0].door_opening == DoorOpeningSize(3, 3, 1)
        choices = await records.record_category_choices(filters=three)
        # Each opening's category has six records, held by one build.
        assert choices.kinds == {BuildKind.DOOR: ChoiceCount(12, 2)}
        assert choices.matching == ChoiceCount(6, 1)
        assert choices.door_sizes == (DoorSizeCount(2, 2, 1, 6, 1), DoorSizeCount(3, 3, 1, 6, 1))
        assert choices.criteria[RecordCriterion.SMALLEST] == ChoiceCount(1, 1)
        # The criterion filter narrows what is listed but not the criteria on offer.
        only_first = await records.record_category_choices(filters=replace(three, criteria=(RecordCriterion.FIRST,)))
        assert only_first.criteria == choices.criteria
        square = replace(all_time, door_opening=DoorOpeningFilter(min_width=2, min_depth=1, shape=OpeningShape.SQUARE))
        assert (await records.list_record_categories(filters=square, page_size=5)).total == 2
        wide = replace(all_time, door_opening=DoorOpeningFilter(shape=OpeningShape.WIDE))
        assert (await records.list_record_categories(filters=wide, page_size=5)).total == 0
        assert await records.count_published_records(filters=wide) == 0

        tagged = replace(smallest, tag_slugs=(pattern.slug,))
        (tagged_category,) = (await records.list_record_categories(filters=tagged, page_size=1)).items
        assert [record.record_id for record in tagged_category] == [two.record_id]
        tagged_choices = await records.record_category_choices(filters=tagged)
        assert tagged_choices.door_sizes == (DoorSizeCount(2, 2, 1, 1, 1),)
        # Tag counts keep the tag filter, since adding a tag narrows what is already listed.
        assert tagged_choices.tags == (TagCount(pattern.slug, "Woven", 1, 1, TagSemanticKind.PATTERN, None),)
        everywhere = (await records.record_category_choices(filters=all_time)).tags
        assert TagCount(pattern.slug, "Woven", 6, 1, TagSemanticKind.PATTERN, None) in everywhere

        (period,) = await records.get_record_history(two.record_id)
        assert period.build_ids == (small_id,)
        assert period.held_until is None
        assert period.metrics == two.metrics
        siblings = await records.list_siblings(two.record_id)
        assert two.record_id not in {sibling.record_id for sibling in siblings}
        assert {(s.criterion, s.version_id) for s in siblings} >= {
            (RecordCriterion.FASTEST, None),
            (RecordCriterion.FIRST, None),
        }
        assert all("2x2" in sibling.catalogue_name.formal.first_line for sibling in siblings)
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
    await RecordComputationService(uow_factory=factory).rebuild(
        kinds=(BuildKind.DOOR,), context=ActingContext.direct(AnonymousActor())
    )

    async with factory() as uow:
        changes = await uow.records.list_holder_changes(filters=all_time, limit=10)
    fastest = next(change for change in changes if change.criterion is RecordCriterion.FASTEST)
    assert fastest.kind is RecordHolderChangeKind.BROKEN
    assert (fastest.previous_holder_build_ids, fastest.holder_build_ids) == ((small_id,), (faster_id,))
    assert (fastest.previous_metrics["opening_time"].value, fastest.metrics["opening_time"].value) == (10, 5)
    assert all(change.holder_build_ids != change.previous_holder_build_ids for change in changes)

    # A record without a result or retirement has no page, so its sibling tab must not link to it.
    async with factory() as uow:
        (first,) = [s for s in await uow.records.list_siblings(two.record_id) if s.criterion is RecordCriterion.FIRST]
    async with sessions() as session, session.begin():
        await session.execute(delete(RecordResult).where(RecordResult.record_id == first.record_id))
    async with factory() as uow:
        assert await uow.records.get_latest_record(first.record_id) is None
        siblings = await uow.records.list_siblings(two.record_id)
    assert {sibling.record_id: sibling.published for sibling in siblings}[first.record_id] is False
    assert first.published


async def test_exact_tags_and_orientation_select_one_category_per_size(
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
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )

        regular = tag("Regular", TagSemanticKind.PATTERN)
        no_slime = tag("No Slime", TagSemanticKind.RESTRICTION)
        no_observers = tag("No Observers", TagSemanticKind.RESTRICTION)
        session.add_all([regular, no_slime, no_observers])
        await session.flush()

        def door(size: int, orientation: DoorOrientationLiteral, *tags: TagDefinition) -> Door:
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
            "trapdoor": door(4, "Trapdoor", regular, no_slime),
        }
        session.add_all(builds.values())
        await session.flush()
        ids = {name: build.id for name, build in builds.items()}

    factory = partial(SqlAlchemyUnitOfWork, sessions)
    await RecordComputationService(uow_factory=factory).rebuild(
        kinds=(BuildKind.DOOR,), context=ActingContext.direct(AnonymousActor())
    )

    async def categories(filters: RecordListFilters) -> set[tuple[str, tuple[int, ...]]]:
        """The inline category names, each with its smallest record's holders."""
        async with factory() as uow:
            page = await uow.records.list_record_categories(
                filters=replace(
                    filters, criteria=(RecordCriterion.SMALLEST,), version_scopes=(RecordVersionShortcut.ALL_TIME,)
                ),
                page_size=20,
            )
        return {(record.catalogue_name.inline, record.holder_build_ids) for (record,) in page.items}

    # The 3x3 door also holds the plain No Slime category, since it meets each subset of its restrictions.
    exact = await categories(RecordListFilters(tag_slugs=(regular.slug, no_slime.slug), exact_tags=True))
    assert {holders for _, holders in exact} == {(ids["exact"],), (ids["superset"],), (ids["trapdoor"],)}
    assert not any("Observers" in name for name, _ in exact)
    loose = await categories(RecordListFilters(tag_slugs=(regular.slug, no_slime.slug)))
    assert exact < loose
    doors = await categories(
        RecordListFilters(door_orientations=("Door",), tag_slugs=(no_slime.slug,), exact_tags=True)
    )
    assert {holders for _, holders in doors} == set()
    regular_doors = RecordListFilters(
        door_orientations=("Door",), tag_slugs=(regular.slug, no_slime.slug), exact_tags=True
    )
    assert {holders for _, holders in await categories(regular_doors)} == {(ids["exact"],), (ids["superset"],)}
    trapdoors = await categories(RecordListFilters(door_orientations=("Trapdoor",)))
    assert {holders for _, holders in trapdoors} == {(ids["trapdoor"],)}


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
                stable_key=name.casefold(),
                display_name=name,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=kind,
                restriction_type="component" if kind is TagSemanticKind.RESTRICTION else None,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )

        full, funnel = tag("Full", TagSemanticKind.PATTERN), tag("Funnel", TagSemanticKind.PATTERN)
        no_slime, silent = tag("Slimeless", TagSemanticKind.RESTRICTION), tag("Silent", TagSemanticKind.SHOWCASE)
        session.add_all([full, funnel, no_slime, silent])
        await session.flush()

        def door(size: int, orientation: DoorOrientationLiteral, creator: CreatorAlias, *tags: TagDefinition) -> Door:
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
            build.build_credits.append(BuildCredit(position=0, name=creator.name, alias_id=creator.id))
            return build

        builds = {
            "full": door(2, "Door", alice, full, silent),
            "funnel": door(3, "Door", bob, funnel, no_slime),
            "trapdoor": door(2, "Trapdoor", bob, full),
        }
        session.add_all(builds.values())
        await session.flush()
        ids = {name: build.id for name, build in builds.items()}

    factory = partial(SqlAlchemyUnitOfWork, sessions)
    await RecordComputationService(uow_factory=factory).rebuild(
        kinds=(BuildKind.DOOR,), context=ActingContext.direct(AnonymousActor())
    )
    smallest = RecordListFilters(criteria=(RecordCriterion.SMALLEST,), version_scopes=(RecordVersionShortcut.ALL_TIME,))

    async def holders(filters: RecordListFilters = smallest) -> list[int]:
        """The holders of each matching category's smallest record, sorted."""
        async with factory() as uow:
            page = await uow.records.list_record_categories(filters=filters, page_size=20)
        return sorted(build_id for (record,) in page.items for build_id in record.holder_build_ids)

    # The funnel door also holds its plain category, since it meets each subset of its restrictions.
    assert await holders() == sorted([ids["full"], ids["funnel"], ids["funnel"], ids["trapdoor"]])
    assert await holders(replace(smallest, any_pattern_slugs=(full.slug,))) == sorted([ids["full"], ids["trapdoor"]])
    assert (
        await holders(replace(smallest, any_pattern_slugs=(full.slug, funnel.slug, "no-such-pattern")))
        == await holders()
    )
    assert await holders(replace(smallest, any_pattern_slugs=("no-such-pattern",))) == []
    assert await holders(replace(smallest, unrestricted=True)) == sorted([ids["full"], ids["funnel"], ids["trapdoor"]])
    assert await holders(replace(smallest, tag_slugs=(silent.slug,))) == [ids["full"]]
    assert await holders(replace(smallest, creator_name_ids=(bob.id,))) == sorted(
        [ids["funnel"], ids["funnel"], ids["trapdoor"]]
    )
    assert await holders(replace(smallest, creator_name_ids=(alice.id, bob.id))) == []

    async with factory() as uow:
        choices = await uow.records.record_category_choices(filters=replace(smallest, door_orientations=("Trapdoor",)))
        # The funnel door holds two of the three door records.
        assert choices.door_orientations == {"Door": ChoiceCount(3, 2), "Trapdoor": ChoiceCount(1, 1)}
        assert choices.creators == (CreatorCount(bob.id, "Bob", 1, 1),)
        bobs = await uow.records.record_category_choices(filters=replace(smallest, creator_name_ids=(bob.id,)))
        assert bobs.creators == (CreatorCount(bob.id, "Bob", 3, 2), CreatorCount(alice.id, "Alice", 1, 1))
        assert silent.slug not in {tag.slug for tag in choices.tags}
        everything = {tag.slug: tag for tag in (await uow.records.record_category_choices(filters=smallest)).tags}
        assert everything[silent.slug] == TagCount(silent.slug, "Silent", 1, 1, TagSemanticKind.SHOWCASE, None)
        assert everything[no_slime.slug] == TagCount(
            no_slime.slug, "Slimeless", 1, 1, TagSemanticKind.RESTRICTION, "component"
        )
        # Pattern counts ignore the any-pattern filter, so the other patterns stay on offer.
        one = await uow.records.record_category_choices(filters=replace(smallest, any_pattern_slugs=(full.slug,)))
        counts = {tag.slug: (tag.records, tag.builds) for tag in one.tags}
        assert (counts[full.slug], counts[funnel.slug]) == ((2, 2), (2, 1))
        assert silent.slug in counts
        assert no_slime.slug not in counts


async def test_reclassifying_a_holder_keeps_the_java_record_id(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory)
    computation = RecordComputationService(uow_factory=factory)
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

    await computation.rebuild(kinds=(BuildKind.DOOR,), context=context)
    java = RecordListFilters(
        edition="Java", criteria=(RecordCriterion.SMALLEST,), version_scopes=(RecordVersionShortcut.ALL_TIME,)
    )
    async with factory() as uow:
        (original,) = (await uow.records.list_published_records(filters=java, page_size=10)).items
        assert original.holder_build_ids == (bedrock_id,)

    async with build_edit_session(migrated_session_factory) as session:
        corrected = await session.get(Door, bedrock_id)
        assert corrected is not None
        corrected.version_spec = "Bedrock"
    await computation.process_queue(context=context)

    async with factory() as uow:
        (current,) = (await uow.records.list_published_records(filters=java, page_size=10)).items
        (bedrock,) = (
            await uow.records.list_published_records(filters=replace(java, edition="Bedrock"), page_size=10)
        ).items
        assert current.record_id == original.record_id
        assert current.holder_build_ids == (java_id,)
        assert bedrock.record_id != current.record_id
        assert bedrock.holder_build_ids == (bedrock_id,)
        assert "Bedrock" in bedrock.catalogue_name.inline
        changes = await uow.records.list_holder_changes(filters=java, limit=10)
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

    factory = partial(SqlAlchemyUnitOfWork, sessions)
    await RecordComputationService(uow_factory=factory).rebuild(
        kinds=(BuildKind.DOOR,), context=ActingContext.direct(AnonymousActor())
    )

    async with factory() as uow:
        smallest = RecordListFilters(
            criteria=(RecordCriterion.SMALLEST,), version_scopes=(RecordVersionShortcut.ALL_TIME,)
        )
        first = await uow.records.list_record_series(filters=smallest, page_size=1)
        # The larger series leads, and a page never splits one.
        assert first.total == 2
        assert first.next is not None
        ((key, plain),) = first.items
        assert [record.door_opening for record in plain] == [DoorOpeningSize(2, 2, 1), DoorOpeningSize(3, 3, 1)]
        assert {record.series_name for record in plain} == {plain[0].series_name}
        assert "2x2" in plain[0].category_name.inline
        assert "2x2" not in plain[0].series_name.inline
        assert "|2x2|" not in key
        ((_, (only,)),) = (
            await uow.records.list_record_series(selector=first.next.selector(), filters=smallest, page_size=1)
        ).items
        assert "Woven" in only.series_name.inline
        empty = await uow.records.list_record_series(selector=PageSelector(offset=2), filters=smallest, page_size=1)
        assert empty.items == ()
        assert empty.total == first.total
        assert empty.prev is not None
        frontier = replace(smallest, criteria=(RecordCriterion.FRONTIER,))
        ((_, (two, three)),) = (await uow.records.list_record_series(filters=frontier, page_size=1)).items
        # Listings skip the rest of the evidence, but series show each size's frontier.
        assert [[p.volume for p in f.points] if f else None for f in (two.frontier, three.frontier)] == [[32], [48]]

    default = replace(smallest, edition="Java", build_kinds=(BuildKind.DOOR,))
    async with factory() as uow:
        choices = await uow.records.record_category_choices(filters=default, use_cache=True)
        await uow.commit()
    async with sessions() as session:
        cached = (await session.scalars(select(RecordChoiceCache))).one()
        assert cached.java is not None
        assert cached.bedrock is None
        generation = cached.generation

    async with factory() as uow:
        assert await uow.records.record_category_choices(filters=default, use_cache=True) == choices

    async with sessions.begin() as session:
        await session.execute(
            update(TagDefinition).where(TagDefinition.stable_key == "woven").values(display_name="Mesh")
        )
    async with sessions() as session:
        cached = (await session.scalars(select(RecordChoiceCache))).one()
        assert cached.java is None
        assert cached.generation == generation + 1
    async with factory() as uow:
        refreshed = await uow.records.record_category_choices(filters=default, use_cache=True)
        assert any(tag.name == "Mesh" for tag in refreshed.tags)
        await uow.commit()
