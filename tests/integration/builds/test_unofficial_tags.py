"""Reviewing unofficial tag names and the builds holding them, in PostgreSQL."""

import math
from collections.abc import Callable
from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application import BuildService
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import BUILD_EDIT, BuildFieldsEdit
from squid.core.builds.application.locks import BuildLockService, BuildLockTracker
from squid.core.builds.application.restrictions import RestrictionService
from squid.core.builds.application.tag_review import TagReview, UnofficialName
from squid.core.builds.application.tag_service import BuildTagService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.models import Info
from squid.core.builds.domain.tags import UnresolvedTags
from squid.core.builds.models import OtherBuild
from squid.core.cache import TtlCache
from squid.core.edits.application import EditExecutor
from squid.core.edits.domain import EditCommand, EditTarget, Revision
from squid.core.pagination import PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.review_queues import ReviewRecord
from squid.core.tags.application import TagService
from squid.core.tags.application.edits import (
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    ProposalValues,
    TagModerationEdit,
    TagProposalEdit,
)
from squid.core.tags.domain import TagSemanticKind, TagValueType
from squid.core.versions.application import VersionService
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER, acting_as
from tests.support.releases import declared
from tests.support.submission_targets import seed_account_and_version


async def test_names_are_grouped_by_kind_and_normalized_spelling(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    async with build_edit_session(migrated_session_factory) as session:
        submitter = Account()
        session.add(submitter)
        await session.flush()
        submitter_id = submitter.id
    infos: list[Info] = [
        {"unknown_restrictions": {"wiring_placement_restrictions": ["Hand-wired"]}, "unknown_patterns": ["Spiral"]},
        {"unknown_restrictions": {"miscellaneous_restrictions": ["hand-wired "]}},
        {"unknown_restrictions": {"component_restrictions": ["Hand-wired"]}},
        {"unknown_showcase_tags": ["Hand-wired"]},
    ]
    ids: list[int] = []
    for info in infos:
        build = OtherBuild(
            submission_status=BuildStatus.APPROVED, submitter_account_id=submitter_id, ai_generated=False
        )
        build.extra_info = info
        await transact(repository, lambda uow, build=build: uow.builds.save(build), commit=True)
        ids.append(build.id)

    async with repository() as uow:
        names = await uow.build_queries.unofficial_names()
        holders = await uow.build_queries.unofficial_holders("restriction", "HAND-WIRED")

    assert names[0] == UnofficialName("restriction", "Hand-wired", 3, (ids[2], ids[1], ids[0]))
    assert {(name.kind, name.builds) for name in names[1:]} == {("pattern", 1), ("showcase", 1)}
    assert holders == (ids[0], ids[1], ids[2])


async def decisions(
    factory: Callable[[], SqlAlchemyUnitOfWork], page_size: int = 1
) -> list[tuple[str, str | None, tuple[int, ...]]]:
    """Walk the tag history page by page, newest first, checking that every page counts them all."""
    found: list[ReviewRecord] = []
    selector = PageSelector()
    while True:
        async with factory() as uow:
            page = await uow.review_archive.page(
                "tags", selector, page_size, viewer=None, all_builds=True, waiting=False, item=None
            )
        found.extend(page.items)
        if page.next is None:
            break
        selector = page.next.selector()
    assert len(found) == page.total
    return [(record.outcome, record.subject, record.accepted) for record in found]


async def test_review_approves_and_drops_names_through_build_edits(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    account_id = await seed_account_and_version(sessions)
    actor = UserActor(account_id=account_id, is_bot_owner=True)
    permissions = PermissionService(uow_factory=factory)
    builds = BuildService(
        BuildLockService(uow_factory=factory, tracker=BuildLockTracker()),
        RestrictionService(uow_factory=factory, definitions=TtlCache(ttl_seconds=math.inf)),
        VersionService(uow_factory=factory, actor=actor),
        BuildTagService(uow_factory=factory),
        uow_factory=factory,
        permissions=permissions,
        actor=actor,
    )
    edits = EditExecutor(
        acting_as(factory, ActingContext.direct(actor)),
        {
            BUILD_EDIT: BuildFieldsEdit(builds),
            PROPOSAL_EDIT: TagProposalEdit(),
            MODERATION_EDIT: TagModerationEdit(permissions),
        },
    )
    tags = TagService(uow_factory=factory)
    review = TagReview(factory, tags, edits, permissions, actor=actor)
    build = OtherBuild(
        submission_status=BuildStatus.APPROVED,
        submitter_account_id=account_id,
        ai_generated=False,
        release_declaration=declared("Java 1.21.0"),
    )
    build.extra_info = {"unknown_showcase_tags": ["Glowing", "junk"]}
    await transact(factory, lambda uow: uow.builds.save(build), commit=True)

    listed = await review.page(PageSelector(), 20)
    assert [(row.name, row.builds, row.examples) for row in listed.items] == [
        ("Glowing", 1, (build.id,)),
        ("junk", 1, (build.id,)),
    ]
    assert (await review.approve("glowing")).mapped == (build.id,)
    for spelling in ("Junk", "junk"):
        proposed = Revision(EditTarget.tag(await tags.reserve_identity()), 0)
        values = ProposalValues(display_name=spelling, value_type=TagValueType.NONE)
        await edits.execute(EditCommand(PROPOSAL_EDIT, (proposed,), values.edit_values()))
    assert (await review.drop("showcase", "JUNK")).mapped == (build.id,)
    # Dropping the name also rejected both proposals of it, which is still one decision.
    assert await decisions(factory) == [("dropped", "Junk", (build.id,)), ("approved", "glowing", (build.id,))]

    async with factory() as uow:
        saved = await uow.builds.get(build.id)
        tag = next(
            tag for tag in await uow.tags.approved(kind=TagSemanticKind.SHOWCASE) if tag.display_name == "glowing"
        )
    assert saved is not None
    assert UnresolvedTags.read(saved.extra_info).showcase == ()
    assert [showcase.key for showcase in BuildState.of(saved).showcase_tags] == [tag.stable_key]
    assert (await review.page(PageSelector(), 20)).total == 0


async def test_publish_and_split_community_tags(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    account_id = await seed_account_and_version(sessions)
    actor = UserActor(account_id=account_id, is_bot_owner=True)
    service = TagService(uow_factory=factory)
    review = TagReview(
        factory,
        service,
        EditExecutor(acting_as(factory, ActingContext.direct(actor)), {}),
        PermissionService(uow_factory=factory),
        actor=actor,
    )
    builds = [
        OtherBuild(
            submitter_account_id=account_id,
            submission_status=BuildStatus.PENDING,
            extra_info={"new_community_tags": [{"name": name, "description": name} for name in names]},
        )
        for names in (["Survival"], ["Survival"], ["Cheap", "Easy"], ["Budget"])
    ]
    async with factory() as uow, uow.builds.editing(actor=account_id, source="test"):
        for build in builds:
            await uow.builds.save(build)
        await uow.commit()
    assert not await service.public_definitions(kind=TagSemanticKind.SHOWCASE, q="Survival")
    async with factory() as uow, uow.builds.editing(actor=account_id, source="test"):
        for build in builds:
            loaded = await uow.builds.get_for_update(build.id)
            assert loaded
            await uow.builds.approve(loaded)
        await uow.commit()
    tags = {tag.display_name: tag for tag in await service.public_definitions(kind=TagSemanticKind.SHOWCASE)}
    source = tags["Survival"]
    revision = await review.revise_community(
        source.id, source.revision, CommunityTag("Survival friendly", "Practical in survival")
    )
    revision = await review.reassign_community(
        source.id, revision, merge_into=None, choices={builds[0].id: [tags["Cheap"].id, tags["Easy"].id]}
    )
    [remaining] = await review.community_uses(source.id)
    assert remaining.build_id == builds[1].id
    assert remaining.definition_revision == source.revision
    await review.reassign_community(source.id, revision, merge_into=None, choices={builds[1].id: []})
    budget = tags["Budget"]
    await review.reassign_community(budget.id, budget.revision, merge_into=tags["Cheap"].id, choices={})
    [cheap] = await service.public_definitions(kind=TagSemanticKind.SHOWCASE, q="Budget")
    assert cheap.build_count == 3
    assert {use.inherited_from for use in await review.community_uses(cheap.id)} == {None, source.id, budget.id}
    assert await decisions(factory) == [
        ("merged", "Budget", (builds[3].id,)),
        ("reassigned", "Survival friendly", (builds[1].id,)),
        ("reassigned", "Survival friendly", (builds[0].id,)),
    ]
