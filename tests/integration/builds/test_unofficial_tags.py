"""Reviewing unofficial tag names and the builds holding them, in PostgreSQL."""

import math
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
from squid.core.builds.domain.models import Info
from squid.core.builds.domain.tags import UnresolvedTags
from squid.core.builds.models import OtherBuild
from squid.core.cache import TtlCache
from squid.core.edits.application import EditExecutor
from squid.core.pagination import PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.tags.application import TagService
from squid.core.tags.application.edits import MODERATION_EDIT, PROPOSAL_EDIT, TagModerationEdit, TagProposalEdit
from squid.core.tags.domain import TagSemanticKind
from squid.core.versions.application import VersionService
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER, acting_as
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
        BuildTagService(uow_factory=factory, restrictions=TtlCache(ttl_seconds=math.inf)),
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
    review = TagReview(factory, TagService(uow_factory=factory), edits, permissions, actor=actor)
    build = OtherBuild(
        submission_status=BuildStatus.APPROVED,
        submitter_account_id=account_id,
        ai_generated=False,
        versions=["Java 1.21.0"],
    )
    build.extra_info = {"unknown_showcase_tags": ["Glowing", "junk"]}
    await transact(factory, lambda uow: uow.builds.save(build), commit=True)

    listed = await review.page(PageSelector(), 20)
    assert [(row.name, row.builds, row.examples) for row in listed.items] == [
        ("Glowing", 1, (build.id,)),
        ("junk", 1, (build.id,)),
    ]
    assert (await review.approve("glowing")).mapped == (build.id,)
    assert (await review.drop("showcase", "JUNK")).mapped == (build.id,)

    async with factory() as uow:
        saved = await uow.builds.get(build.id)
        tag = next(
            tag for tag in await uow.tags.approved(kind=TagSemanticKind.SHOWCASE) if tag.display_name == "glowing"
        )
    assert saved is not None
    assert UnresolvedTags.read(saved.extra_info).showcase == ()
    assert [showcase.key for showcase in BuildState.of(saved).showcase_tags] == [tag.stable_key]
    assert (await review.page(PageSelector(), 20)).total == 0
