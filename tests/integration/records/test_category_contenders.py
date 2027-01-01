"""A category's contender search lists exactly the builds its records were computed from."""

from dataclasses import replace
from functools import partial
from unittest.mock import create_autospec

import anyio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import AnonymousActor
from squid.core.builds.domain import BuildStatus, StoredDoorOrientation
from squid.core.builds.domain.measurements import BuildSize, DoorMeasurements
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Build, Door, Extender
from squid.core.records.application import RecordComputationService
from squid.core.records.application.ports import RecordBuildReader
from squid.core.records.application.queries import PublicRecordQueryService
from squid.core.records.application.read_models import RecordListFilters
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.models import RecordCategoryMembership
from squid.core.records.timeline_models import RecordCategory
from squid.core.tags.domain import RecordOperator, TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.expansion import expansion_document


async def test_contender_search_lists_each_category_membership(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Supersets of restrictions, families and Java builds without releases are listed; other sizes are not."""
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

        woven = tag("Woven", TagSemanticKind.PATTERN)
        no_slime = tag("No Slime", TagSemanticKind.RESTRICTION)
        no_observers = tag("No Observers", TagSemanticKind.RESTRICTION)
        trapdoor = tag("Full Trapdoor", TagSemanticKind.RESTRICTION)
        tileable = tag("Tileable", TagSemanticKind.RESTRICTION)
        full_tileable = tag("Full Tileable", TagSemanticKind.RESTRICTION)
        tileable.restriction_type = full_tileable.restriction_type = "wiring-placement"
        session.add_all([woven, no_slime, no_observers, trapdoor, tileable, full_tileable])
        await session.flush()

        def tagged[B: Build](build: B, *tags: TagDefinition) -> B:
            build.tags.extend(TagAssignment(definition) for definition in (woven, *tags))
            return build

        def door(
            width: int, depth: int | None, *tags: TagDefinition, orientation: StoredDoorOrientation = "Door"
        ) -> Door:
            return tagged(
                Door(
                    submitter_account_id=account.id,
                    submission_status=BuildStatus.APPROVED,
                    orientation=orientation,
                    door_width=width,
                    door_height=3,
                    door_depth=depth,
                    width=width + 2,
                    height=5,
                    depth=4,
                    normal_opening_time=10 + width,
                ),
                *tags,
            )

        def extender(direction: str, length: int, *tags: TagDefinition) -> Extender:
            return tagged(
                Extender(
                    submitter_account_id=account.id,
                    submission_status=BuildStatus.APPROVED,
                    orientation=direction,
                    extension_length=length,
                    width=3,
                    height=3,
                    depth=length + 2,
                    extension_time=length,
                    retraction_time=length,
                ),
                *tags,
            )

        def tiles(volume: int, *tags: TagDefinition) -> Door:
            build = door(3, None, *tags)
            tile = DoorMeasurements(door_dimensions=(3, 3, None), size=BuildSize(reported_volume=volume))
            spec = build.spec()
            assert spec.door is not None
            build.apply_spec(replace(spec, details=replace(spec.door, tile=tile)))
            return build

        family = door(4, None, no_slime)
        spec = family.spec()
        assert spec.door is not None
        family.apply_spec(replace(spec, details=replace(spec.door, parameterization=expansion_document())))
        builds = {
            "slime": door(3, None, no_slime),
            "both": door(3, 1, no_slime, no_observers),
            "plain": door(3, None),
            "deep": door(3, 2, no_slime),
            "wide": door(4, None, no_slime),
            "family": family,
            "skydoor": door(3, None, no_slime, orientation="Skydoor"),
            "trapdoor": door(3, None, no_slime, trapdoor, orientation="Skydoor"),
            "tiles": tiles(24, tileable),
            "full_tiles": tiles(30, tileable, full_tileable),
            "pending": door(3, None, no_slime),
            "up": extender("Upward", 6, no_slime),
            "up_plain": extender("Upward", 6),
            "side": extender("Horizontal", 6),
            "short": extender("Upward", 3),
        }
        builds["pending"].submission_status = BuildStatus.PENDING
        session.add_all(builds.values())
        await session.flush()
        ids = {name: build.id for name, build in builds.items()}

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR, BuildKind.EXTENDER))

    tiled = {"tiles", "full_tiles"}
    scaling = {"family", *tiled}
    names = {build_id: name for name, build_id in ids.items()}
    compared: dict[CategoryIdentity, set[str]] = {}
    async with sessions() as session:
        memberships = (
            await session.execute(
                select(RecordCategory, RecordCategoryMembership.build_ids)
                .join(RecordCategoryMembership, RecordCategoryMembership.category_id == RecordCategory.id)
                .where(RecordCategoryMembership.version_id.is_(None))
            )
        ).all()
    assert memberships
    async with factory() as uow:
        for category, members in memberships:
            identity = category.identity
            slugs, _ = await uow.record_queries.category_tags((*identity.shape.pattern_ids, *identity.restriction_ids))
            search = identity.search(slugs, trapdoor_id=await uow.record_queries.trapdoor_id())
            assert search is not None, identity
            page = await uow.build_queries.list_page(
                statuses=frozenset({BuildStatus.APPROVED}), filters=search.filters, page_size=50
            )
            listed = {names[build.id] for build in page.items}
            assert listed == {names[build_id] for build_id in members}, identity
            assert listed <= tiled or not listed & tiled, "one tile was compared with a whole door"
            # Doors of many sizes, whose own numbers are of one example, have no single measure.
            competitors = await uow.build_queries.measured(search.filters)
            measured = {names[build.id]: (build.volume, build.time) for build in competitors.builds}
            assert measured.keys() == listed - scaling, identity
            assert competitors.unmeasured == len(listed & scaling)
            assert measured.get("slime", (100, 13)) == (100, 13)
            compared[identity] = listed

    slime_3x3 = next(
        listed
        for identity, listed in compared.items()
        if identity.shape == DoorShape("3x3", "Door", (woven.id,)) and identity.restriction_ids == (no_slime.id,)
    )
    assert slime_3x3 == {"slime", "both", "family"}
    assert any(listed == {"slime", "both", "plain", "family"} for listed in compared.values())
    assert any(listed == {"up", "up_plain"} for listed in compared.values())

    async with factory() as uow:
        page = await uow.record_queries.list_published_records(
            filters=RecordListFilters(tag_ids=(tileable.id,)), page_size=50
        )
    results = [listed.record for listed in page.items]
    assert {(r.criterion, r.holder_build_ids) for r in results} == {(RecordCriterion.SMALLEST, (ids["tiles"],))}
    assert results[0].name.formal.first_line == "Smallest Tileable 3x3 Woven Door"

    async def holders(filters: RecordListFilters) -> set[str]:
        async with factory() as uow:
            page = await uow.record_queries.list_published_records(filters=filters, page_size=50)
        return {names[build_id] for listed in page.items for build_id in listed.record.holder_build_ids}

    extenders = RecordListFilters(build_kinds=(BuildKind.EXTENDER,))
    assert await holders(replace(extenders, extender_directions=("Horizontal",))) == {"side"}
    assert "short" not in await holders(replace(extenders, measurements=(("length", 6, None),)))

    service = PublicRecordQueryService(create_autospec(RecordBuildReader, instance=True), uow_factory=factory)
    (both,) = await service.build_categories(ids["both"])
    assert (both.edition, both.opening) == ("Java", "3x3x1")
    assert sorted(both.restriction_slug) == sorted((no_slime.slug, no_observers.slug))
    (plain,) = await service.build_categories(ids["plain"])
    assert plain.restriction_slug == ()
    assert await service.build_categories(ids["family"]) == ()
    assert await service.build_categories(ids["pending"]) == ()
