"""Build persistence and edit-time tag resolution against migrated PostgreSQL."""

import math
from dataclasses import replace
from functools import partial
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import ClaimStatus, ProfileUpdate
from squid.core.accounts.models import Account
from squid.core.builds.application.queries import CreatorCollaborator
from squid.core.builds.application.tag_service import BuildTagService
from squid.core.builds.application.tags import apply_build_tags, replace_showcase_tags
from squid.core.builds.domain import (
    BuildCategory,
    BuildListFilters,
    BuildStatus,
    DoorOpeningFilter,
    DoorOrientationLiteral,
    OpeningChoice,
    ShowcaseTag,
)
from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.infrastructure.repository import PostgresBuildRepository
from squid.core.builds.models import (
    BUILD_CLASS_BY_CATEGORY,
    Build,
    BuildLink,
    BuildVersionReport,
    Door,
    Entrance,
    Extender,
    OtherBuild,
)
from squid.core.cache import TtlCache
from squid.core.errors import InvalidStateError, ValidationError
from squid.core.filters import MatchMode, SetMatchMode
from squid.core.messages.domain import MessageRef, MessageSnapshot
from squid.core.settings.models import ServerSetting
from squid.core.sync.models import DiscordSyncQueueItem
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAlias, TagApplicability, TagDefinition
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER
from tests.support.expansion import expansion_document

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

_ALL_BUILD_KINDS = tuple(category.value for category in BuildCategory)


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


def _make_build(category: BuildCategory, account_id: int) -> Build:
    """A fully populated build whose tag names all resolve."""
    common: dict[str, Any] = {
        "submission_status": BuildStatus.PENDING,
        "submitter_account_id": account_id,
        "versions": ["Java 1.21.0"],
        "version_spec": "1.21+",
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
    if category is BuildCategory.DOOR:
        return Door(
            **common,
            patterns=["Full Lamp"],
            door_width=2,
            door_height=3,
            door_depth=1,
            orientation="Trapdoor",
            normal_opening_time=12,
            normal_closing_time=15,
            visible_opening_time=10,
            visible_closing_time=13,
        )
    if category is BuildCategory.ENTRANCE:
        return Entrance(**common, door_height=3, normal_opening_time=5, visible_closing_time=12)
    if category is BuildCategory.EXTENDER:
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
    assert {tag.definition.stable_key for tag in loaded.tags} == {tag.definition.stable_key for tag in saved.tags}


async def _resolve_and_save(
    session_factory: async_sessionmaker[AsyncSession],
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    build: Build,
) -> None:
    """Persist the way the application service does: resolve tags, then save."""
    await apply_build_tags(
        build,
        BuildTagService(
            uow_factory=partial(SqlAlchemyUnitOfWork, session_factory, TEST_WORKER),
            restrictions=TtlCache(ttl_seconds=math.inf),
        ),
    )
    await transact(
        repository,
        lambda uow: uow.builds.save(build),
        commit=True,
    )


async def test_persisting_a_build_for_an_unknown_account_is_refused(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    with pytest.raises(InvalidStateError):
        await _resolve_and_save(migrated_session_factory, repository, _make_build(BuildCategory.DOOR, 999_999))


@pytest.mark.parametrize("category", list(BuildCategory), ids=lambda category: category.value)
async def test_update_round_trip_preserves_category_fields(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    category: BuildCategory,
) -> None:
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    build = _make_build(category, account_id)
    await _resolve_and_save(migrated_session_factory, repository, build)
    assert build.id is not None

    build.description = "Edited description"
    build.width = 9
    if isinstance(build, Door):
        build.door_width = 4
        build.normal_opening_time = 20
        build.timing_convention = TimingConvention.MID
    elif isinstance(build, Extender):
        build.extension_length = 11
        build.extension_time = 30
    await _resolve_and_save(migrated_session_factory, repository, build)

    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    _assert_round_trip(build, loaded)
    if isinstance(loaded, Door):
        assert loaded.timing_convention is TimingConvention.MID


async def test_credit_ids_follow_credits_through_edits(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    build = _make_build(BuildCategory.UTILITY, account_id)
    await _resolve_and_save(migrated_session_factory, repository, build)
    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    alice, bob = loaded.credits
    assert alice.credit_id is not None
    assert bob.credit_id is not None
    edited = loaded.copy_for_edit()
    edited.credits = [replace(bob, display_role="ROM programming"), *name_credits(["Charlie"])]
    await _resolve_and_save(migrated_session_factory, repository, edited)
    saved = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert saved is not None
    assert saved.credits[0].credit_id == bob.credit_id
    assert saved.credits[0].display_role == "ROM programming"
    assert saved.credits[1].credit_id not in {None, alice.credit_id, bob.credit_id}


async def test_approval_and_claims_attribute_only_selected_credits(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await _seed_catalogue(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    async with migrated_session_factory.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        public_id = creator.public_account_id
    assert public_id is not None
    first = _make_build(BuildCategory.UTILITY, account_id)
    first.credits = [replace(name_credits(["Shared"])[0], proposed_account_id=public_id)]
    await _resolve_and_save(migrated_session_factory, factory, first)
    pending = await transact(factory, lambda uow: uow.builds.get(first.id))
    assert pending is not None
    assert pending.credits[0].account_id is None
    assert pending.credits[0].proposed_account_id == public_id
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
    second = _make_build(BuildCategory.UTILITY, account_id)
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


async def test_creator_stats_rank_collaborators_by_shared_builds(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Collaborators leave out the subject and count a person once per shared build."""
    account_id = await _seed_catalogue(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    async with migrated_session_factory.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        public_id = creator.public_account_id
    for names in (["Lead", "Partner"], ["Lead", "Partner", "Third"], ["Lead", "Partner", "partner"]):
        build = _make_build(BuildCategory.UTILITY, account_id)
        lead, *others = name_credits(names)
        build.credits = [replace(lead, proposed_account_id=public_id), *others]
        await _resolve_and_save(migrated_session_factory, factory, build)
        await transact(factory, lambda uow, build=build: uow.builds.approve(build), commit=True)

    async with factory() as uow:
        by_account = await uow.build_queries.creator_builds(BuildListFilters(public_account_ids=(public_id,)))
        lead_alias = await uow.accounts.get_alias_by_name("Lead")
        assert lead_alias is not None
        by_name = await uow.build_queries.creator_builds(BuildListFilters(creator_name_ids=(lead_alias.id,)))
    # "partner" folds into Partner's alias, so the third build counts once for them.
    expected = (
        CreatorCollaborator("Partner", None, 3),
        CreatorCollaborator("Third", None, 1),
    )
    assert by_account.collaborators == expected
    assert by_name.collaborators == expected

    async with factory() as uow:
        specialists = await uow.build_queries.specialists(BuildListFilters(categories=(BuildCategory.UTILITY,)))
        assert await uow.build_queries.specialists(BuildListFilters(categories=(BuildCategory.DOOR,))) == ()
    assert [(person.name, person.account_id, person.build_count) for person in specialists] == [
        ("Lead", public_id, 3),
        ("Partner", None, 3),
        ("Third", None, 1),
    ]


async def test_credit_ownership_moves_unlinked_credits_to_the_owner_once_claimed(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A claim covers only the credits under a name that the claimant does not already own."""
    account_id = await _seed_catalogue(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    async with migrated_session_factory.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        creator_id, public_id = creator.id, creator.public_account_id
    builds = []
    for owned in (True, False):
        build = _make_build(BuildCategory.UTILITY, account_id)
        credit = name_credits(["Solo"])[0]
        build.credits = [replace(credit, proposed_account_id=public_id) if owned else credit]
        await _resolve_and_save(migrated_session_factory, factory, build)
        await transact(factory, lambda uow, build=build: uow.builds.approve(build), commit=True)
        builds.append(build)
    unowned = await transact(factory, lambda uow: uow.builds.get(builds[1].id))
    assert unowned is not None
    credit_id = unowned.credits[0].credit_id
    assert credit_id is not None

    async with factory() as uow:
        alias = await uow.accounts.get_alias_by_name("Solo")
        assert alias is not None
        ownership = await uow.accounts.credit_ownership(alias.id, viewer_account_id=creator_id)
        assert [(owner.account_id, owner.build_count) for owner in ownership.owners] == [(public_id, 1)]
        assert [credit.credit_id for credit in ownership.unlinked] == [credit_id]
        assert ownership.unattributed_build_count == 1
        assert ownership.pending_credit_ids == frozenset()
    claim = await transact(
        factory,
        lambda uow: uow.accounts.request_claim(name="Solo", account_id=creator_id),
        commit=True,
    )
    async with factory() as uow:
        pending = await uow.accounts.credit_ownership(alias.id, viewer_account_id=creator_id)
        assert pending.pending_credit_ids == {credit_id}
        assert (await uow.accounts.credit_ownership(alias.id, viewer_account_id=None)).pending_credit_ids == set()
    await transact(
        factory,
        lambda uow: uow.accounts.resolve_claim(
            claim_id=claim.id, status=ClaimStatus.APPROVED, resolved_by_account_id=account_id, reassign=False
        ),
        commit=True,
    )
    async with factory() as uow:
        claimed = await uow.accounts.credit_ownership(alias.id, viewer_account_id=None)
    assert [(owner.account_id, owner.name, owner.build_count) for owner in claimed.owners] == [(public_id, "Solo", 2)]
    assert claimed.unlinked == ()
    assert claimed.unattributed_build_count == 0
    with pytest.raises(ValidationError):
        await transact(factory, lambda uow: uow.accounts.request_claim(name="Solo", account_id=creator_id))


async def test_name_listing_filters_by_the_owner_of_that_credit(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """An owner filter on a name matches the name's own credit; hidden owners count as unattributed."""
    account_id = await _seed_catalogue(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    async with migrated_session_factory.begin() as session:
        owner, other_owner, hidden = Account(), Account(), Account()
        session.add_all((owner, other_owner, hidden))
        await session.flush()
        other_id = other_owner.public_account_id
        owner_id, hidden_id = owner.public_account_id, hidden.public_account_id
    ids: dict[str, int] = {}
    # "elsewhere" credits the owner under another name and leaves this one unowned.
    for label, names, owners in (
        ("owned", ["Shared"], [owner_id]),
        ("elsewhere", ["Other", "Shared"], [owner_id, None]),
        ("hidden", ["Shared"], [hidden_id]),
        ("both", ["Shared", "Other"], [owner_id, other_id]),
        ("unrelated", ["Shared", "Outside"], [owner_id, other_id]),
    ):
        build = _make_build(BuildCategory.UTILITY, account_id)
        build.credits = [
            replace(credit, proposed_account_id=public_id)
            for credit, public_id in zip(name_credits(names), owners, strict=True)
        ]
        await _resolve_and_save(migrated_session_factory, factory, build)
        await transact(factory, lambda uow, build=build: uow.builds.approve(build), commit=True)
        ids[label] = build.id
    async with factory() as uow:
        hidden_account = await uow.accounts.account_id_for_public_id(hidden_id)
        assert hidden_account is not None
        await uow.accounts.upsert_profile(hidden_account, ProfileUpdate(hidden=True).validated())
        await uow.commit()

    async with factory() as uow:
        alias = await uow.accounts.get_alias_by_name("Shared")
        assert alias is not None

        async def listed(names: tuple[int, ...] = (alias.id,), **filters: Any) -> set[str]:
            page = await uow.build_queries.list_page(
                statuses=frozenset({BuildStatus.APPROVED}),
                filters=BuildListFilters(creator_name_ids=names, **filters),
                page_size=10,
            )
            return {label for label, build_id in ids.items() if build_id in {build.id for build in page.items}}

        assert await listed(public_account_ids=(owner_id,)) == {"owned", "both", "unrelated"}
        assert await listed(unattributed=True) == {"elsewhere", "hidden"}
        other = await uow.accounts.get_alias_by_name("Other")
        assert other is not None
        accounts = (owner_id, other_id)
        names = (alias.id, other.id)
        assert await listed(names, public_account_ids=accounts, account_match=MatchMode.ALL) == {"both"}
        assert await listed(names, public_account_ids=accounts, creator_match=SetMatchMode.ALL) == {"both"}
        assert await listed(
            names, public_account_ids=accounts, creator_match=SetMatchMode.ALL, account_match=MatchMode.ALL
        ) == {"both"}
        ownership = await uow.accounts.credit_ownership(alias.id, viewer_account_id=None)
    assert [owner.account_id for owner in ownership.owners] == [owner_id]
    assert ownership.unattributed_build_count == 2


async def test_listing_combines_selections_within_each_field(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account = await _seed_catalogue(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")
    door = _make_build(BuildCategory.DOOR, account)
    utility = _make_build(BuildCategory.UTILITY, account)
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
        assert await listed(BuildListFilters(categories=(BuildCategory.DOOR, BuildCategory.UTILITY))) == both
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


async def test_alias_resolves_to_canonical_display_name(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A restriction submitted under an alias canonicalizes at edit time."""
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    build = _make_build(BuildCategory.UTILITY, account_id)
    build.component_restrictions = [OBSERVERLESS_ALIAS]
    await _resolve_and_save(migrated_session_factory, repository, build)
    assert build.id is not None

    # apply_build_tags rewrote the field to the canonical display name.
    assert build.component_restrictions == ["Observerless"]
    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    assert loaded.component_restrictions == ["Observerless"]


async def test_source_messages_round_trip(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    build = _make_build(BuildCategory.OTHER, account_id)
    request_id = 1_291_550_870_810_394_625
    attachment_id = request_id - (1 << 22)
    request_time = Instant.from_timestamp(1_728_000_123_456, unit="millisecond")
    frozen = OtherBuild(
        submission_status=build.submission_status,
        submitter_account_id=account_id,
        versions=["Java 1.21.0"],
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
    assert loaded.source_message_content == "the original submission text"
    # The submission link points at the request, not at a trailing image.
    assert loaded.original_link == f"https://discord.com/channels/4000/5000/{request_id}"
    stored = await transact(repository, lambda uow: uow.messages.get(request_id))
    assert stored is not None
    assert stored.author_id == 7000
    assert stored.content == "the original submission text"
    assert stored.created_at == loaded.submission_time


async def test_saving_a_build_keeps_newer_source_message_content(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A build edit must not roll back a Discord edit recorded after the build was loaded."""
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    source = MessageSnapshot(id=6100, guild_id=4000, channel_id=5000, author_id=7000, content="original")
    build = OtherBuild(
        submission_status=BuildStatus.PENDING,
        submitter_account_id=account_id,
        versions=["Java 1.21.0"],
        source_messages=(source,),
    )
    await transact(
        repository,
        lambda uow: uow.builds.save(build),
        commit=True,
    )
    assert build.id is not None

    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    await transact(repository, lambda uow: uow.messages.record_edit(6100, "edited", Instant.now()), commit=True)
    edited = loaded.copy_for_edit()
    edited.description = "changed"
    await transact(
        repository,
        lambda uow: uow.builds.save(edited),
        commit=True,
    )

    stored = await transact(repository, lambda uow: uow.messages.get(6100))
    assert stored is not None
    assert stored.content == "edited"
    reloaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert reloaded is not None
    assert reloaded.description == "changed"
    assert reloaded.source_message_content == "edited"
    assert reloaded.source_messages == (MessageRef(6100, channel_id=5000, guild_id=4000),)

    generation = select(DiscordSyncQueueItem.generation).where(
        DiscordSyncQueueItem.resource_kind == "build", DiscordSyncQueueItem.source_key == str(build.id)
    )
    async with migrated_session_factory() as session:
        before_delete = (await session.execute(generation)).scalar_one()
    await transact(repository, lambda uow: uow.messages.mark_deleted((6100,), Instant.now()), commit=True)
    async with migrated_session_factory() as session:
        assert (await session.execute(generation)).scalar_one() > before_delete
    reloaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert reloaded is not None
    assert reloaded.source_message_content is None
    assert reloaded.original_link == "https://discord.com/channels/4000/5000/6100"


async def test_one_message_can_source_several_builds(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A build-log message can supply origin for every build in a submission bundle."""
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    shared = MessageSnapshot(id=8000, guild_id=4000, channel_id=5000, author_id=7000, content="two doors")

    build_ids: list[int] = []
    for _ in range(2):
        build = OtherBuild(
            submission_status=BuildStatus.PENDING,
            submitter_account_id=account_id,
            versions=["Java 1.21.0"],
            source_messages=(shared,),
        )
        await transact(
            repository,
            lambda uow, build=build: uow.builds.save(build),
            commit=True,
        )
        assert build.id is not None
        build_ids.append(build.id)

    linked = await transact(repository, lambda uow: uow.builds.list_for_source_message(8000))
    assert [build.id for build in linked] == sorted(build_ids)
    async with repository() as uow:
        sources = await uow.recalculation_proposals.sources({shared.id})
    evidence = sources[shared.id]
    assert evidence.content == shared.content
    assert evidence.link == shared.link
    assert evidence.build_ids == tuple(sorted(build_ids))
    for build_id in build_ids:
        loaded = await transact(repository, lambda uow, build_id=build_id: uow.builds.get(build_id))
        assert loaded is not None
        assert [message.id for message in loaded.source_messages] == [8000]


# --- Edit-time tags handling ---------------------------------------------


async def test_unknown_restriction_is_recorded_at_edit_time_and_round_trips(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    build = _make_build(BuildCategory.UTILITY, account_id)
    build.component_restrictions = ["Imaginary Component"]
    await apply_build_tags(
        build,
        BuildTagService(
            uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
            restrictions=TtlCache(ttl_seconds=math.inf),
        ),
    )

    # Retain the unrecognized name in extra_info and remove it from the resolved
    # restriction list before saving, so reloading preserves both representations.
    assert build.extra_info.get("unknown_restrictions") == {"component_restrictions": ["Imaginary Component"]}
    assert build.component_restrictions == []

    await transact(
        repository,
        lambda uow: uow.builds.save(build),
        commit=True,
    )
    assert build.id is not None
    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    _assert_round_trip(build, loaded)


async def test_listing_filters_doors_and_entrances_by_opening(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """An opening expression keeps doors and entrances whose opening matches; trapdoors also match flipped.

    An unknown opening or another kind never matches.
    """
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    builds: dict[str, Build] = {}
    openings: dict[str, tuple[int | None, int | None, int | None, DoorOrientationLiteral | None]] = {
        "square": (3, 3, None, "Door"),
        "deep": (3, 3, 2, "Door"),
        "wide": (4, 2, 1, "Door"),
        "trapdoor": (3, 4, 1, "Trapdoor"),
        "unknown": (None, None, None, None),
    }
    for name, (width, height, depth, orientation) in openings.items():
        door = _make_build(BuildCategory.DOOR, account_id)
        assert isinstance(door, Door)
        door.door_width, door.door_height, door.door_depth = width, height, depth
        door.orientation = orientation
        builds[name] = door
    builds["entrance"] = Entrance(submitter_account_id=account_id, door_width=3, door_height=3)
    builds["extender"] = _make_build(BuildCategory.EXTENDER, account_id)
    for build in builds.values():
        build.submission_status = BuildStatus.APPROVED
        await _resolve_and_save(migrated_session_factory, repository, build)
    names = {build.id: name for name, build in builds.items()}

    async def listed(expression: str, categories: tuple[BuildCategory, ...] = ()) -> set[str]:
        filters = BuildListFilters(categories=categories, door_opening=DoorOpeningFilter.parse(expression))
        async with repository() as uow:
            page = await uow.build_queries.list_page(
                statuses=frozenset({BuildStatus.APPROVED}), filters=filters, page_size=10
            )
        return {names[build.id] for build in page.items}

    assert await listed("") == set(builds)
    assert await listed("3x3") == {"square", "deep", "entrance"}
    assert await listed("3x3", (BuildCategory.DOOR,)) == {"square", "deep"}
    assert await listed("3x3x1") == {"square", "entrance"}
    assert await listed("any x any x 2+") == {"deep"}
    assert await listed("wide") == {"wide", "trapdoor"}
    assert await listed("tall") == {"trapdoor"}
    assert await listed("4x3") == {"trapdoor"}
    assert await listed("nx(n-1)") == {"trapdoor"}
    assert await listed("2n x n") == {"wide"}
    assert await listed("nxn, n>=4") == set()
    assert await listed("3+x3+") == {"square", "deep", "trapdoor", "entrance"}

    async with repository() as uow:
        choices = await uow.build_queries.opening_choices(BuildListFilters())
    # The trapdoor's 3x4 is also 4x3, so it counts toward n-1 and wide as well.
    assert choices == (
        OpeningChoice("3x3", 3),
        OpeningChoice("3x4", 1),
        OpeningChoice("4x2", 1),
        OpeningChoice("nxn", 3),
        OpeningChoice("nx(n+1)", 1),
        OpeningChoice("nx(n-1)", 1),
        OpeningChoice("wide", 2),
        OpeningChoice("tall", 1),
    )


async def test_exact_opening_lists_families_where_they_compete(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """An exact opening keeps a family at the sizes it builds and ignores its sample size."""
    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    family = _make_build(BuildCategory.DOOR, account_id)
    assert isinstance(family, Door)
    # The test family builds widths 2, 3, 5, 6, ... and odd heights, so its 4x4 sample never competes.
    family.door_width, family.door_height, family.orientation = 4, 4, "Door"
    family.parameterization = expansion_document()
    family.submission_status = BuildStatus.APPROVED
    await _resolve_and_save(migrated_session_factory, repository, family)

    async def listed(expression: str) -> bool:
        filters = BuildListFilters(door_opening=DoorOpeningFilter.parse(expression))
        async with repository() as uow:
            page = await uow.build_queries.list_page(
                statuses=frozenset({BuildStatus.APPROVED}), filters=filters, page_size=10
            )
        return [build.id for build in page.items] == [family.id]

    assert await listed("3x3x1")
    assert await listed("6x5x1")
    assert not await listed("4x4x1")
    assert not await listed("4x3x1")
    # Ranges still read the stored size.
    assert await listed("4x4")


# --- Property-based round trip -----------------------------------------------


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
def _build_values(draw: st.DrawFn) -> tuple[BuildCategory, dict[str, object]]:
    category = draw(st.sampled_from(list(BuildCategory)))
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
    if category is BuildCategory.DOOR:
        values["door_width"] = draw(st.integers(min_value=1, max_value=10))
        values["door_height"] = draw(st.integers(min_value=1, max_value=10))
        values["orientation"] = draw(st.sampled_from(["Door", "Skydoor", "Trapdoor"]))
        values["patterns"] = draw(st.lists(st.sampled_from(list(KNOWN_PATTERNS)), max_size=2, unique=True))
        values["normal_opening_time"] = draw(st.none() | st.integers(min_value=0, max_value=10_000))
    elif category is BuildCategory.EXTENDER:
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
    values: tuple[BuildCategory, dict[str, object]],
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
        versions=["Java 1.21.0"],
        **field_values,  # type: ignore[arg-type]
    )
    await _resolve_and_save(session_factory, repository, build)
    assert build.id is not None

    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    _assert_round_trip(build, loaded)


async def test_detached_build_preview_changes_only_on_explicit_save(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from tests.support.database import assert_loaded_detached

    account_id = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    submitted = _make_build(BuildCategory.DOOR, account_id)
    await _resolve_and_save(migrated_session_factory, repository, submitted)
    loaded = await transact(repository, lambda uow: uow.builds.get(submitted.id))
    assert loaded is not None
    assert_loaded_detached(loaded)
    assert_loaded_detached(loaded, attributes={"links", "tags"})
    for assignment in loaded.tags:
        assert_loaded_detached(assignment)
        assert_loaded_detached(assignment.definition)

    preview = loaded.copy_for_edit()
    preview.width = (loaded.width or 0) + 1
    preview.extra_info["unknown_patterns"] = ["preview only"]
    preview.add_link("image", "https://example.com/preview.png")
    preview.tags[0].evidence = "preview evidence"
    assert loaded.extra_info.get("unknown_patterns") != ["preview only"]
    assert "https://example.com/preview.png" not in loaded.image_urls
    assert loaded.tags[0].evidence != "preview evidence"

    unchanged = await transact(repository, lambda uow: uow.builds.get(loaded.id))
    assert unchanged is not None
    assert unchanged.width == loaded.width
    assert unchanged.revision == loaded.revision

    await transact(
        repository,
        lambda uow: uow.builds.save(preview),
        commit=True,
    )
    saved = await transact(repository, lambda uow: uow.builds.get(loaded.id))
    assert saved is not None
    assert saved.width == preview.width
    assert saved.extra_info.get("unknown_patterns") == ["preview only"]
    assert "https://example.com/preview.png" in saved.image_urls
    assert saved.revision == loaded.revision + 1


async def test_source_read_preserves_unclassified_links(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from uuid import uuid4

    owner = await _seed_catalogue(migrated_session_factory)
    draft_id = uuid4()
    build = OtherBuild(submitter_account_id=owner, source_submission_draft_id=draft_id)
    build.links = [BuildLink(url="https://example.com/unclassified", media_type=None)]
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(
        repository,
        lambda uow: uow.builds.save(build),
        commit=True,
    )

    async with build_edit_session(migrated_session_factory) as session:
        loaded = await PostgresBuildRepository(lambda: session).get_by_source_submission_draft_id(draft_id)
        assert loaded is not None
        assert not session.dirty

    async with migrated_session_factory() as session:
        links = (await session.scalars(select(BuildLink).where(BuildLink.build_id == build.id))).all()
        assert [(link.url, link.media_type) for link in links] == [("https://example.com/unclassified", None)]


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
    build = _make_build(BuildCategory.UTILITY, account_id)
    await _resolve_and_save(migrated_session_factory, repository, build)
    assert build.id is not None
    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    restrictions = loaded.restrictions

    tags = BuildTagService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        restrictions=TtlCache(ttl_seconds=math.inf),
    )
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
    build = _make_build(BuildCategory.DOOR, account)
    build.compatibility = BuildCompatibility((EditionClaims("Bedrock"),))
    await _resolve_and_save(migrated_session_factory, repository, build)

    build.compatibility = BuildCompatibility((EditionClaims("Java"),))
    with pytest.raises(InvalidBuildError, match=r"Observerless .*Bedrock only"):
        await _resolve_and_save(migrated_session_factory, repository, build)
    loaded = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert loaded is not None
    assert loaded.compatibility == BuildCompatibility((EditionClaims("Bedrock"),))
    assert loaded.versions == []

    build.component_restrictions = []
    await _resolve_and_save(migrated_session_factory, repository, build)


@pytest.mark.parametrize("outcome", ["attested", "submission_date"])
async def test_removing_an_edition_preserves_its_evidence(
    migrated_session_factory: async_sessionmaker[AsyncSession], outcome: str
) -> None:
    account = await _seed_catalogue(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    build = OtherBuild(submitter_account_id=account, versions=["Java 1.21.0"])
    await transact(repository, lambda uow: uow.builds.save(build), commit=True)
    async with build_edit_session(migrated_session_factory) as session:
        release = (await session.scalars(select(Version.id).where(Version.data_version == 3953))).one()
        session.add(BuildVersionReport(build_id=build.id, version_id=release, outcome=outcome))
        await session.flush()
        await session.execute(select(func.refresh_build_compatibility(build.id)))

    build.compatibility = BuildCompatibility((EditionClaims("Bedrock"),))
    if outcome == "attested":
        with pytest.raises(InvalidBuildError, match=r"Java 1\.21\.0"):
            await transact(repository, lambda uow: uow.builds.save(build), commit=True)
    else:
        await transact(repository, lambda uow: uow.builds.save(build), commit=True)
    stored = await transact(repository, lambda uow: uow.builds.get(build.id))
    assert stored is not None
    assert stored.effective_version_names == (["Java 1.21.0"] if outcome == "attested" else [])
    async with migrated_session_factory() as session:
        report = await session.scalar(select(BuildVersionReport).where(BuildVersionReport.build_id == build.id))
        assert report is not None
        assert report.outcome == outcome
