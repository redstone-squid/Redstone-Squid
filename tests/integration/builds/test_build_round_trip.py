"""Build persistence and edit-time tag resolution against migrated PostgreSQL."""

import hashlib
from dataclasses import replace
from functools import partial
from typing import Any
from uuid import uuid4

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import ClaimStatus, ProfileUpdate
from squid.core.accounts.models import Account
from squid.core.builds.application.queries import BuildListSort, ExpandableSummary
from squid.core.builds.application.services import BuildService
from squid.core.builds.application.tag_service import BuildTagService
from squid.core.builds.application.tags import apply_build_tags, replace_showcase_tags
from squid.core.builds.domain import (
    BuildListFilters,
    BuildStatus,
    DoorOpeningFilter,
    FlyingMachineSpec,
    OpeningChoice,
    ShowcaseTag,
    StoredDoorOrientation,
)
from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.expansion import (
    ExpansionFormulas,
    ExpansionParameter,
    ExpansionTiming,
    ExpansionVariant,
)
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.version_spec import EditionSpec, VersionSpec
from squid.core.builds.errors import BuildEditValidationError, InvalidBuildError
from squid.core.builds.models import (
    BUILD_CLASS_BY_CATEGORY,
    Build,
    BuildCatalogueEntry,
    BuildLink,
    Door,
    Entrance,
    Extender,
    FlyingMachine,
    OtherBuild,
)
from squid.core.filters import MatchMode, MeasurementBounds, SetMatchMode
from squid.core.messages.domain import MessageRef, MessageSnapshot
from squid.core.schematics.domain.flight import Flight, MovementMode
from squid.core.schematics.domain.models import SchematicFormat
from squid.core.schematics.models import SchematicFile
from squid.core.settings.models import ServerSetting
from squid.core.submissions.domain.build_edit import DraftFileEdit, EditFileSelection
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.infrastructure.official import sync_official_tags
from squid.core.tags.models import TagAlias, TagApplicability, TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.creator_credits import creator_of
from tests.support.database import TEST_WORKER
from tests.support.releases import declared
from tests.support.submission_targets import seed_account_and_version
from tests.unit.schematics.fakes import make_analysis

# Canonical display names of the official tags seeded below, one per
# restriction type plus two patterns. Tests that expect a clean round trip
# must draw restriction/pattern names from these.
KNOWN_RESTRICTIONS = {
    "wiring-placement": "Seamless",
    "animated": "Instant",
    "component": "Observerless",
    "miscellaneous": "Locational",
}
KNOWN_PATTERNS = ("Regular", "Full Lamp")
OBSERVERLESS_ALIAS = "No Observers"

_ALL_BUILD_KINDS = tuple(category.value for category in BuildKind)


def _official_tag(
    *,
    stable_key: str,
    display_name: str,
    semantic_kind: TagSemanticKind,
    restriction_type: str | None = None,
    aliases: tuple[str, ...] = (),
) -> TagDefinition:
    return TagDefinition(
        stable_key=stable_key,
        display_name=display_name,
        normalized_name=" ".join(display_name.casefold().split()),
        authority=TagAuthority.OFFICIAL,
        semantic_kind=semantic_kind,
        restriction_type=restriction_type,
        value_type=TagValueType.NONE,
        moderation_status=TagModerationStatus.APPROVED,
        aliases=[TagAlias(alias=alias, normalized_alias=" ".join(alias.casefold().split())) for alias in aliases],
        applicabilities=[TagApplicability(build_kind=kind) for kind in _ALL_BUILD_KINDS],
    )


async def _seed_catalogue(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Seed one account, one version, one server, and the official tags."""
    async with build_edit_session(session_factory) as session:
        account = Account()
        session.add(account)
        session.add(ServerSetting(server_id=4000))
        session.add(
            Version(
                edition="Java",
                label="1.21.0",
                sort_order=102100,
                data_version=3953,
            )
        )
        session.add_all(
            [
                _official_tag(
                    stable_key="seamless",
                    display_name="Seamless",
                    semantic_kind=TagSemanticKind.RESTRICTION,
                    restriction_type="wiring-placement",
                ),
                _official_tag(
                    stable_key="instant",
                    display_name="Instant",
                    semantic_kind=TagSemanticKind.RESTRICTION,
                    restriction_type="animated",
                ),
                _official_tag(
                    stable_key="observerless",
                    display_name="Observerless",
                    semantic_kind=TagSemanticKind.RESTRICTION,
                    restriction_type="component",
                    aliases=(OBSERVERLESS_ALIAS,),
                ),
                _official_tag(
                    stable_key="locational",
                    display_name="Locational",
                    semantic_kind=TagSemanticKind.RESTRICTION,
                    restriction_type="miscellaneous",
                ),
                _official_tag(
                    stable_key="pattern-regular",
                    display_name="Regular",
                    semantic_kind=TagSemanticKind.PATTERN,
                ),
                _official_tag(
                    stable_key="pattern-full-lamp",
                    display_name="Full Lamp",
                    semantic_kind=TagSemanticKind.PATTERN,
                ),
                _official_tag(stable_key="compact", display_name="Compact", semantic_kind=TagSemanticKind.SHOWCASE),
            ]
        )
        await session.flush()
        return account.id


def _make_build(category: BuildKind, account_id: int) -> Build:
    """A fully populated build whose tag names all resolve."""
    common: dict[str, Any] = {
        "submission_status": BuildStatus.PENDING,
        "submitter_account_id": account_id,
        "version_spec_json": declared("Java 1.21.0"),
        "unresolved_versions": "1.21+",
        "width": 5,
        "height": 7,
        "depth": 3,
        "wiring_placement_restrictions": [KNOWN_RESTRICTIONS["wiring-placement"]],
        "animated_restrictions": [KNOWN_RESTRICTIONS["animated"]],
        "component_restrictions": [KNOWN_RESTRICTIONS["component"]],
        "miscellaneous_restrictions": [KNOWN_RESTRICTIONS["miscellaneous"]],
        "credits": name_credits(["Alice", "Bob"], legacy=True),
        "links": [
            BuildLink(url="https://example.com/a.png", media_type="image"),
            BuildLink(url="https://example.com/a.mp4", media_type="video"),
            BuildLink(url="https://example.com/world.zip", media_type="world-download"),
            BuildLink(url="https://example.com/a.schem", media_type="schematic"),
            BuildLink(url="https://example.com/render.png", media_type="render"),
        ],
        "display_name": "Round trip probe",
        "completion_time": "~2 seconds",
        "completion_evidence": "https://example.com/evidence",
        "description": "A build with every mappable field populated.",
        "ai_generated": False,
    }
    if category is BuildKind.DOOR:
        return Door(
            **common,
            patterns=["Regular", "Full Lamp"],
            door_width=2,
            door_height=3,
            door_depth=1,
            orientation="Skydoor",
            normal_opening_time=12,
            normal_closing_time=15,
            visible_opening_time=10,
            visible_closing_time=13,
        )
    if category is BuildKind.ENTRANCE:
        return Entrance(**common, door_height=3, normal_opening_time=5, visible_closing_time=12)
    if category is BuildKind.EXTENDER:
        return Extender(
            **common,
            patterns=["Full Lamp"],
            orientation="Upward",
            extension_length=6,
            extender_type="Regular",
        )
    return BUILD_CLASS_BY_CATEGORY[category](**common)


def _assert_round_trip(saved: Build, loaded: Build) -> None:
    assert type(loaded) is type(saved)
    assert (loaded.width, loaded.height, loaded.depth) == (saved.width, saved.height, saved.depth)
    assert {link.url for link in loaded.links} == {link.url for link in saved.links}
    assert [tag.definition.stable_key for tag in loaded.tags] == [tag.definition.stable_key for tag in saved.tags]
    assert loaded.patterns == saved.patterns


async def _resolve_and_save(
    session_factory: async_sessionmaker[AsyncSession],
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    build: Build,
) -> None:
    """Persist the way the application service does: resolve tags, then save."""
    await apply_build_tags(
        build,
        BuildTagService(uow_factory=partial(SqlAlchemyUnitOfWork, session_factory, TEST_WORKER)),
    )
    await transact(
        repository,
        lambda uow: uow.builds.save(build),
        commit=True,
    )


async def test_approval_and_claims_attribute_only_selected_credits(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await _seed_catalogue(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    async with migrated_session_factory.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        public_id = (await creator_of(session, creator.id)).public_id
        await creator_of(session, account_id)
    first = _make_build(BuildKind.UTILITY, account_id)
    first.credits = [replace(name_credits(["Shared"])[0], proposed_creator_id=public_id)]
    await _resolve_and_save(migrated_session_factory, factory, first)
    pending = await transact(factory, lambda uow: uow.builds.get(first.id))
    assert pending is not None
    assert pending.credits[0].account_id is None
    assert pending.credits[0].proposed_creator_id == public_id
    assert not pending.is_maintainer(creator.id)
    await transact(factory, lambda uow: uow.builds.approve(first), commit=True)
    approved = await transact(factory, lambda uow: uow.builds.get(first.id))
    assert approved is not None
    assert approved.credits[0].account_id == public_id
    claim = await transact(
        factory,
        lambda uow: uow.accounts.request_claim(name="Shared", account_id=account_id),
        commit=True,
    )
    second = _make_build(BuildKind.UTILITY, account_id)
    second.credits = name_credits(["Shared"])
    await _resolve_and_save(migrated_session_factory, factory, second)
    await transact(factory, lambda uow: uow.builds.approve(second), commit=True)
    await transact(
        factory,
        lambda uow: uow.accounts.resolve_claim(
            claim_id=claim.id, status=ClaimStatus.APPROVED, resolved_by_account_id=account_id, reassign=True
        ),
        commit=True,
    )
    claimed = await transact(factory, lambda uow: uow.builds.get(first.id))
    other = await transact(factory, lambda uow: uow.builds.get(second.id))
    assert claimed is not None
    assert claimed.credits[0].account_id is not None
    assert claimed.credits[0].account_id != public_id
    assert other is not None
    assert other.credits[0].account_id is None

    assert claimed.credits[0].name_id is not None
    name_filter = BuildListFilters(creator_name_ids=(claimed.credits[0].name_id,))
    account_filter = BuildListFilters(public_account_ids=(claimed.credits[0].account_id,))
    async with factory() as uow:
        stats = await uow.build_queries.creator_builds(name_filter)
        assert len(stats.build_ids) == 2
        assert sum(year.count for year in stats.builds_by_year) == 2
        assert len((await uow.build_queries.creator_builds(account_filter)).build_ids) == 1
        await uow.accounts.upsert_profile(account_id, ProfileUpdate(hidden=True).validated())
        await uow.commit()
    async with factory() as uow:
        assert not (await uow.build_queries.creator_builds(account_filter)).build_ids
        assert len((await uow.build_queries.creator_builds(name_filter)).build_ids) == 2
        assert list(await uow.suggestions.creators("Shared", limit=5)) == ["Shared"]
        assert not await uow.suggestions.creator_profiles("Shared", limit=5)
        hidden = await uow.builds.get(first.id)
        assert hidden is not None
        assert hidden.credits[0].account_id is None


async def test_listing_combines_selections_within_each_field(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account = await _seed_catalogue(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    door = _make_build(BuildKind.DOOR, account)
    utility = _make_build(BuildKind.UTILITY, account)
    door.credits = name_credits(["Alice", "Bob"])
    utility.credits = name_credits(["Alice"])
    utility.component_restrictions = []
    for build in (door, utility):
        build.compatibility_attestation = CompatibilityChoice("Java 1.21.0")
        await _resolve_and_save(migrated_session_factory, factory, build)
        await transact(factory, lambda uow, build=build: uow.builds.approve(build), commit=True)

    async with migrated_session_factory() as session:
        observerless = (
            await session.scalars(select(TagDefinition.id).where(TagDefinition.stable_key == "observerless"))
        ).one()
        seamless = (await session.scalars(select(TagDefinition.id).where(TagDefinition.stable_key == "seamless"))).one()
        version = (await session.scalars(select(Version.id).where(Version.data_version == 3953))).one()
    async with factory() as uow:

        async def listed(filters: BuildListFilters) -> set[int]:
            page = await uow.build_queries.list_page(
                filters=filters, statuses=frozenset({BuildStatus.APPROVED}), page_size=10
            )
            assert page.total == len(page.items)
            return {build.id for build in page.items}

        both = {door.id, utility.id}
        assert await listed(BuildListFilters(categories=(BuildKind.DOOR, BuildKind.UTILITY))) == both
        alice = await uow.accounts.get_alias_by_name("Alice")
        bob = await uow.accounts.get_alias_by_name("Bob")
        assert alice is not None
        assert bob is not None
        creators = BuildListFilters(creator_name_ids=(alice.id, bob.id))
        assert await listed(creators) == both
        assert await listed(replace(creators, creator_match=SetMatchMode.ALL)) == {door.id}
        tags = BuildListFilters(tag_ids=(seamless, observerless))
        assert await listed(tags) == {door.id}
        assert await listed(replace(tags, tag_match=MatchMode.ANY)) == both
        versions = BuildListFilters(version_ids=(version, -1))
        assert await listed(versions) == both
        assert await listed(replace(versions, version_match=MatchMode.ALL)) == set()


async def test_source_messages_round_trip(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    build = _make_build(BuildKind.OTHER, account_id)
    request_id = 1_291_550_870_810_394_625
    attachment_id = request_id - (1 << 22)
    request_time = Instant.from_timestamp(1_728_000_123_456, unit="millisecond")
    frozen = OtherBuild(
        submission_status=build.submission_status,
        submitter_account_id=account_id,
        version_spec_json=declared("Java 1.21.0"),
        source_messages=(
            MessageSnapshot(
                id=request_id,
                guild_id=4000,
                channel_id=5000,
                author_id=7000,
                content="the original submission text",
                created_at=request_time,
            ),
            MessageSnapshot(id=attachment_id, guild_id=4000, channel_id=5000, author_id=7000, content="a follow-up"),
        ),
    )
    await transact(
        repository,
        lambda uow: uow.builds.save(frozen),
        commit=True,
    )
    assert frozen.id is not None

    loaded = await transact(repository, lambda uow: uow.builds.get(frozen.id))
    assert loaded is not None
    assert loaded.submission_time == request_time
    assert loaded.completion_time is None
    assert loaded.completion_at == request_time
    assert loaded.source_messages == (
        MessageRef(request_id, channel_id=5000, guild_id=4000),
        MessageRef(attachment_id, channel_id=5000, guild_id=4000),
    )
    assert await transact(repository, lambda uow: uow.moderation.source_contents(frozen.id)) == {
        request_id: "the original submission text",
        attachment_id: "a follow-up",
    }
    # The submission link points at the request, not at a trailing image.
    assert loaded.original_link == f"https://discord.com/channels/4000/5000/{request_id}"
    stored = await transact(repository, lambda uow: uow.messages.get(request_id))
    assert stored is not None
    assert stored.author_id == 7000
    assert stored.content == "the original submission text"
    assert stored.created_at == loaded.submission_time


async def test_listing_filters_doors_and_entrances_by_opening(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """An opening expression keeps doors and entrances whose opening matches; skydoors also match flipped.

    An unknown opening or another kind never matches. An expandable door matches any opening it
    supports, and one chosen opening measures, filters and sorts it there.
    """
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    builds: dict[str, Build] = {}
    openings: dict[str, tuple[int | None, int | None, int | None, StoredDoorOrientation]] = {
        "square": (3, 3, None, "Door"),
        "deep": (3, 3, 2, "Door"),
        "wide": (4, 2, 1, "Door"),
        "skydoor": (3, 4, 1, "Skydoor"),
        "unknown": (None, None, None, "Door"),
    }
    for name, (width, height, depth, orientation) in openings.items():
        door = _make_build(BuildKind.DOOR, account_id)
        assert isinstance(door, Door)
        door.door_width, door.door_height, door.door_depth = width, height, depth
        door.orientation = orientation
        builds[name] = door
    builds["entrance"] = Entrance(submitter_account_id=account_id, door_width=3, door_height=3)
    builds["extender"] = _make_build(BuildKind.EXTENDER, account_id)
    formulas = ExpansionFormulas(
        parameters=(
            ExpansionParameter(name="n", minimum=5, maximum_kind="unbounded", initial_steps=(), repeating_steps=(2,)),
        ),
        branches=(
            ExpansionVariant(
                opening_width="n",
                opening_height="3",
                volume="40+20n",
                timings=(ExpansionTiming(method="opening", expression="n", unit="game_tick"),),
            ),
        ),
    )
    expandable = Door(submitter_account_id=account_id, orientation="Door", scaling=ExpandableDoor(formulas))
    builds["expandable"] = expandable
    for build in builds.values():
        build.submission_status = BuildStatus.APPROVED
        await _resolve_and_save(migrated_session_factory, repository, build)
    names = {build.id: name for name, build in builds.items()}

    async def listed(expression: str, categories: tuple[BuildKind, ...] = ()) -> set[str]:
        filters = BuildListFilters(categories=categories, door_opening=DoorOpeningFilter.parse(expression))
        async with repository() as uow:
            page = await uow.build_queries.list_page(
                statuses=frozenset({BuildStatus.APPROVED}), filters=filters, page_size=10
            )
        return {names[build.id] for build in page.items}

    assert await listed("") == set(builds)
    assert await listed("3x3") == {"square", "deep", "entrance"}
    assert await listed("3x3", (BuildKind.DOOR,)) == {"square", "deep"}
    assert await listed("3x3x1") == {"square", "entrance"}
    assert await listed("any x any x 2+") == {"deep"}
    assert await listed("wide") == {"wide", "skydoor", "expandable"}
    assert await listed("tall") == {"skydoor"}
    assert await listed("4x3") == {"skydoor"}
    assert await listed("nx(n-1)") == {"skydoor"}
    assert await listed("2n x n") == {"wide"}
    assert await listed("nxn, n>=4") == set()
    assert await listed("3+x3+") == {"square", "deep", "skydoor", "entrance", "expandable"}
    assert await listed("5x3") == await listed("5x3x1") == {"expandable"}
    assert await listed("6x3") == set()

    async def smallest(opening: str, measurements: MeasurementBounds = ()) -> list[tuple[str, int | None]]:
        filters = BuildListFilters(
            categories=(BuildKind.DOOR,),
            door_opening=DoorOpeningFilter.parse(opening),
            measurements=measurements,
        )
        async with repository() as uow:
            page = await uow.build_queries.list_summaries(
                statuses=frozenset({BuildStatus.APPROVED}),
                filters=filters,
                sort=BuildListSort.SMALLEST_VOLUME,
                page_size=10,
            )
        shown = [(item, item.scaling) for item in page.items]
        return [
            (names[item.id], scaling.at.volume if isinstance(scaling, ExpandableSummary) and scaling.at else None)
            for item, scaling in shown
        ]

    assert await smallest("5x3", (("volume", 140, 140), ("opening_time", 5, 5))) == [("expandable", 140)]
    assert await smallest("5x3", (("volume", 141, None),)) == []
    assert (await smallest("3+x3+"))[-1] == ("expandable", None)

    async with repository() as uow:
        choices = await uow.build_queries.opening_choices(BuildListFilters())
    # The skydoor's 3x4 is also 4x3, so it counts toward wide as well.
    assert choices == (
        OpeningChoice("3x3", 3),
        OpeningChoice("nxn", 3),
        OpeningChoice("nx(n+1)", 1),
        OpeningChoice("wide", 3),
        OpeningChoice("tall", 1),
    )


# The pools are disjoint per media type: build_links' primary key is
# (build_id, url), so one URL cannot carry two media types on the same build.
_IMAGE_URLS = st.lists(
    st.sampled_from(["https://example.com/one.png", "https://example.com/two.png"]),
    max_size=2,
    unique=True,
)
_VIDEO_URLS = st.lists(
    st.sampled_from(["https://example.com/one.mp4", "https://example.com/two.mp4"]),
    max_size=2,
    unique=True,
)


@st.composite
def _build_values(draw: st.DrawFn) -> tuple[BuildKind, dict[str, object]]:
    category = draw(st.sampled_from(list(BuildKind)))
    values: dict[str, object] = {
        "width": draw(st.none() | st.integers(min_value=1, max_value=100)),
        "height": draw(st.none() | st.integers(min_value=1, max_value=100)),
        "depth": draw(st.none() | st.integers(min_value=1, max_value=100)),
        "description": draw(st.none() | st.text(st.characters(codec="utf-8", exclude_categories=("C",)), max_size=80)),
        "credits": name_credits(
            draw(st.lists(st.sampled_from(["Alice", "Bob", "Charlie"]), max_size=3, unique=True)), legacy=True
        ),
        "links": [
            *(BuildLink(url=url, media_type="image") for url in draw(_IMAGE_URLS)),
            *(BuildLink(url=url, media_type="video") for url in draw(_VIDEO_URLS)),
        ],
        "component_restrictions": draw(
            st.lists(st.sampled_from([KNOWN_RESTRICTIONS["component"]]), max_size=1, unique=True)
        ),
        "miscellaneous_restrictions": draw(
            st.lists(st.sampled_from([KNOWN_RESTRICTIONS["miscellaneous"]]), max_size=1, unique=True)
        ),
        "ai_generated": draw(st.booleans()),
    }
    if category is BuildKind.DOOR:
        values["door_width"] = draw(st.integers(min_value=1, max_value=10))
        values["door_height"] = draw(st.integers(min_value=1, max_value=10))
        values["orientation"] = draw(st.sampled_from(["Door", "Skydoor"]))
        values["patterns"] = draw(st.lists(st.sampled_from(list(KNOWN_PATTERNS)), max_size=2, unique=True))
        values["normal_opening_time"] = draw(st.none() | st.integers(min_value=0, max_value=10_000))
    elif category is BuildKind.EXTENDER:
        values["extension_length"] = draw(st.none() | st.integers(min_value=1, max_value=30))
        values["patterns"] = draw(st.lists(st.sampled_from(list(KNOWN_PATTERNS)), max_size=2, unique=True))
    return category, values


@pytest.fixture
async def seeded_factory(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> tuple[async_sessionmaker[AsyncSession], int]:
    """One seeded database shared by every hypothesis example of a test."""
    account_id = await _seed_catalogue(migrated_session_factory)
    return migrated_session_factory, account_id


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(values=_build_values())
async def test_round_trip_property(
    seeded_factory: tuple[async_sessionmaker[AsyncSession], int],
    values: tuple[BuildKind, dict[str, object]],
) -> None:
    """Compare each generated build after tag resolution and save.

    Examples share the seeded catalogue and database, but each inserts and reads
    its own build row.
    """
    session_factory, account_id = seeded_factory
    repository = partial(SqlAlchemyUnitOfWork, session_factory, TEST_WORKER)
    category, field_values = values

    build = BUILD_CLASS_BY_CATEGORY[category](
        submission_status=BuildStatus.PENDING,
        submitter_account_id=account_id,
        version_spec_json=declared("Java 1.21.0"),
        **field_values,  # type: ignore[arg-type]
    )
    await _resolve_and_save(session_factory, repository, build)
    assert build.id is not None

    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    _assert_round_trip(build, loaded)


async def test_an_edited_flying_machine_keeps_the_rows_of_unchanged_movements(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account = await _seed_catalogue(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    slow = MovementMode((0, 0, 1), 10**137)
    fast, back = MovementMode((0, 0, 1), 10, 12, 18), MovementMode((0, 0, -1), 10)
    machine = _make_build(BuildKind.OTHER, account)
    machine.catalogue_entries = [BuildCatalogueEntry("fmdb", "2005")]
    await _resolve_and_save(migrated_session_factory, factory, machine)
    spec = machine.spec().with_category(BuildKind.FLYING_MACHINE)
    spec = replace(spec, details=FlyingMachineSpec(modes=(slow, fast)))

    # Detached, as the service stages it: tags of a loaded build would otherwise join the session.
    loaded = await transact(factory, lambda uow: uow.builds.get(machine.id))
    assert loaded is not None
    target = loaded.recategorized(BuildKind.FLYING_MACHINE)
    target.apply_spec(spec)

    async def moved(uow: SqlAlchemyUnitOfWork) -> None:
        current = await uow.builds.get_for_update(machine.id)
        assert current is not None
        await uow.builds.change_category(current, target)

    async def saved() -> FlyingMachine:
        build = await transact(factory, lambda uow: uow.builds.get(machine.id))
        assert isinstance(build, FlyingMachine)
        return build

    await transact(factory, moved, commit=True)
    before = await saved()
    assert before.modes == (fast, slow)

    async def found(**filters: Any) -> bool:
        async with factory() as uow:
            page = await uow.build_queries.list_page(
                statuses=frozenset(BuildStatus), filters=BuildListFilters(**filters), page_size=50
            )
        return [build.id for build in page.items] == [machine.id]

    assert await found(flight=Flight.HORIZONTAL, measurements=(("speed", 1.5, None), ("push_limit", None, 12)))
    assert not await found(flight=Flight.UPWARD)
    # Each bound fits one of the movements, but neither movement fits both.
    assert not await found(measurements=(("speed", None, 1.5), ("push_limit", 1, None)))

    edited = before.copy_for_edit()
    faster = replace(fast, push_limit=13)
    edited.apply_spec(replace(before.spec(), details=FlyingMachineSpec(modes=(faster, back))))
    await _resolve_and_save(migrated_session_factory, factory, edited)

    after = await saved()
    assert after.modes == (back, faster)
    assert [entry.url for entry in after.catalogue_entries] == ["https://flying-machine-db.vercel.app/?id=2005"]
    rows = [
        {row.to_mode().displacement: row.id for row in build.mode_rows if row.cycle_time == 10}
        for build in (before, after)
    ]
    assert rows[1][fast.displacement] == rows[0][fast.displacement]
    async with factory() as uow:
        (listed,) = await uow.build_queries.get_summaries((machine.id,))
    assert "2-way Horizontal Flying Machine 2 b/s" in str(listed)


async def test_a_flying_machines_schematic_decides_its_component_tags(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account = await seed_account_and_version(migrated_session_factory)
    async with migrated_session_factory.begin() as session:
        await sync_official_tags(session, OFFICIAL_TAGS)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    machine = FlyingMachine(submitter_account_id=account, version_spec_json=declared("Java 1.21.0"))
    machine.component_restrictions = ["Slimeless"]
    await _resolve_and_save(migrated_session_factory, factory, machine)

    async def measured(data: bytes, block: str) -> dict[str, str]:
        digest = hashlib.sha256(data).hexdigest()
        analysis = make_analysis(sha256=digest, block_count=2, block_counts={"minecraft:observer": 1, block: 1})
        async with migrated_session_factory.begin() as session:
            session.add(
                SchematicFile(
                    sha256=digest,
                    byte_size=len(data),
                    source_format=SchematicFormat.LITEMATIC,
                    object_key=f"schematics/{digest[:2]}/{digest}",
                )
            )

        async def attach(uow: SqlAlchemyUnitOfWork) -> None:
            await uow.schematic_metadata.record_analysis(machine.id, digest, analysis, primary=True)

        await transact(factory, attach, commit=True)
        return await tags()

    async def tags() -> dict[str, str]:
        build = await transact(factory, lambda uow: uow.builds.get(machine.id))
        assert build is not None
        return {tag.definition.display_name: tag.origin for tag in build.tags}

    async def pistons() -> int | None:
        build = await transact(factory, lambda uow: uow.builds.get(machine.id))
        assert isinstance(build, FlyingMachine)
        return build.piston_count

    async def require_schematic(removing: tuple[int, ...] = ()) -> None:
        selection = EditFileSelection(remove_schematics=removing)
        async with factory() as uow:
            await BuildService.require_schematic(uow, machine, DraftFileEdit(uuid4(), (), (), None, selection))

    with pytest.raises(BuildEditValidationError):
        await require_schematic()
    assert await tags() == {"Slimeless": "submitted"}
    # A moved block's identity is missing from the counts, so the person's choice stands.
    assert await measured(b"moving", "minecraft:moving_piston") == {"Slimeless": "submitted"}
    assert await pistons() is None
    sticky_free = dict.fromkeys(("Push-only", "Slimeball-less", "No Redstone Blocks", "No Entities"), "measured")
    assert await measured(b"plain", "minecraft:piston") == sticky_free | {"Slimeless": "measured"}
    assert await pistons() == 1
    assert await measured(b"honey", "minecraft:honey_block") == sticky_free
    assert await pistons() == 0

    # An edit cannot contradict the schematic either way.
    loaded = await transact(factory, lambda uow: uow.builds.get(machine.id))
    assert loaded is not None
    edited = loaded.copy_for_edit()
    edited.component_restrictions = ["Slimeless"]
    await _resolve_and_save(migrated_session_factory, factory, edited)
    assert await tags() == sticky_free

    # So does a file that a later release reads differently.
    reread = make_analysis(
        sha256=hashlib.sha256(b"honey").hexdigest(),
        block_count=3,
        block_counts={
            "minecraft:sticky_piston[extended=true]": 1,
            "minecraft:piston_head[type=sticky]": 1,
            "minecraft:redstone_block": 1,
        },
        analyzer_version="nucleation-1.0",
    )
    async with factory() as uow:
        assert await uow.schematic_metadata.replace_analysis(reread, ()) == 1
        await uow.commit()
    assert await tags() == {"Slimeless": "measured", "No Entities": "measured"}
    # An extended piston counts once.
    assert await pistons() == 1

    async with factory() as uow:
        attached = tuple(row.id for row in await uow.schematic_metadata.list_for_build(machine.id))
    await require_schematic(attached[:1])
    with pytest.raises(BuildEditValidationError):
        await require_schematic(attached)


async def test_tracked_status_change_advances_the_revision_once(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner = await _seed_catalogue(migrated_session_factory)
    build = OtherBuild(submitter_account_id=owner)
    async with (
        SqlAlchemyUnitOfWork(migrated_session_factory, TEST_WORKER) as uow,
        uow.builds.editing(actor="test_fixture", source="fixture"),
    ):
        await uow.builds.save(build)
        await uow.commit()
    assert build.id is not None
    previous_revision = build.revision
    async with (
        SqlAlchemyUnitOfWork(migrated_session_factory, TEST_WORKER) as uow,
        uow.builds.editing(actor="test_fixture", source="fixture"),
    ):
        tracked = await uow.builds.get_for_update(build.id)
        assert tracked is not None
        await uow.builds.approve(tracked)
        assert tracked.submission_status is BuildStatus.APPROVED
        await uow.commit()
    async with SqlAlchemyUnitOfWork(migrated_session_factory, TEST_WORKER) as uow:
        loaded = await uow.builds.get(build.id)
        assert loaded is not None
        assert loaded.revision == previous_revision + 1
        assert loaded.submission_status is BuildStatus.APPROVED


async def test_showcase_tags_are_replaced_by_key_beside_resolved_restrictions(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    build = _make_build(BuildKind.UTILITY, account_id)
    await _resolve_and_save(migrated_session_factory, repository, build)
    assert build.id is not None
    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    restrictions = loaded.restrictions

    tags = BuildTagService(uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER))
    await replace_showcase_tags(loaded, [ShowcaseTag("compact")], tags)
    await _resolve_and_save(migrated_session_factory, repository, loaded)

    reloaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert reloaded is not None
    showcase = [
        tag.definition.stable_key for tag in reloaded.tags if tag.definition.semantic_kind is TagSemanticKind.SHOWCASE
    ]
    assert showcase == ["compact"]
    assert reloaded.restrictions == restrictions


async def test_edition_edit_rechecks_assigned_tags(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    account = await _seed_catalogue(migrated_session_factory)
    async with build_edit_session(migrated_session_factory) as session:
        definition = await session.scalar(select(TagDefinition).where(TagDefinition.stable_key == "observerless"))
        assert definition is not None
        definition.edition = "Bedrock"
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    build = _make_build(BuildKind.DOOR, account)
    build.version_spec = VersionSpec(bedrock=EditionSpec())
    await _resolve_and_save(migrated_session_factory, repository, build)

    build.version_spec = VersionSpec(java=EditionSpec())
    with pytest.raises(InvalidBuildError, match=r"Observerless .*Bedrock only"):
        await _resolve_and_save(migrated_session_factory, repository, build)
    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    assert loaded.version_spec == VersionSpec(bedrock=EditionSpec())
    assert loaded.versions == []

    build.component_restrictions = []
    await _resolve_and_save(migrated_session_factory, repository, build)
