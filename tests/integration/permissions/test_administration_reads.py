"""Permission administration addressed by stored row, as the HTTP API uses it."""

from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, UserActor
from squid.core.errors import ConflictError, NotFoundError, ServiceUnavailableError
from squid.core.pagination import FIRST_PAGE
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.administration import PermissionAdministrationService
from squid.core.permissions.application.changes import AssignRole, RemoveGrant, SetGrant, SetRoleInclude, SetRolePattern
from squid.core.permissions.domain import Reason
from squid.core.permissions.domain.models import (
    AccountGrantSubject,
    ExternalRoleGrantSubject,
    PatternMode,
    PermissionSubjectFilters,
)
from tests.support.database import TEST_WORKER

OWNER = ActingContext.direct(UserActor(account_id=None, discord_user_id=1, is_bot_owner=True))
NODE = "build.submission.approve"


async def account(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions.begin() as session:
        row = Account()
        session.add(row)
        await session.flush()
        return row.id


def administration(sessions: async_sessionmaker[AsyncSession]) -> partial[PermissionAdministrationService]:
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    return partial(PermissionAdministrationService, PermissionService(uow_factory=factory), uow_factory=factory)


async def test_a_stored_grant_is_explained_and_revoked_by_its_id(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    admin = administration(migrated_session_factory)
    subject = AccountGrantSubject(await account(migrated_session_factory))
    await admin(actor=OWNER.effective).grant(subject=subject, pattern=NODE)
    (grant,) = await admin(actor=OWNER.effective).rules_for(
        filters=PermissionSubjectFilters.for_subject(account_id=subject.account_id)
    )

    (decision,) = await admin(actor=OWNER.effective).explain(subject, nodes=(NODE,))
    assert decision.allowed
    assert decision.reason is Reason.RULE
    assert decision.decisive_rule is not None

    await admin(actor=OWNER.effective).revoke_stored(grant.id)
    assert (
        await admin(actor=OWNER.effective).rules_for(
            filters=PermissionSubjectFilters.for_subject(account_id=subject.account_id)
        )
        == ()
    )
    with pytest.raises(NotFoundError):
        await admin(actor=OWNER.effective).revoke_stored(grant.id)


async def test_an_assignment_is_removed_by_its_id(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    admin = administration(migrated_session_factory)
    role = await admin(actor=OWNER.effective).create_role(slug="api-reviewer", name="Reviewer", rank=3)
    subject = ExternalRoleGrantSubject(guild_id=10, discord_role_id=20)
    await admin(actor=OWNER.effective).assign(await admin(actor=OWNER.effective).role_by_id(role.id), subject=subject)
    (assignment,) = await admin(actor=OWNER.effective).assignments_for(
        filters=PermissionSubjectFilters.for_subject(discord_role_id=20)
    )

    await admin(actor=OWNER.effective).unassign_stored(assignment.id)

    assert (
        await admin(actor=OWNER.effective).assignments_for(
            filters=PermissionSubjectFilters.for_subject(discord_role_id=20)
        )
        == ()
    )


async def test_explaining_an_account_in_a_guild_needs_discord(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    admin = administration(migrated_session_factory)

    with pytest.raises(ServiceUnavailableError):
        await admin(actor=OWNER.effective).explain(
            AccountGrantSubject(await account(migrated_session_factory)), guild_id=10
        )


async def test_audit_anchors_page_newest_first(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    admin = administration(migrated_session_factory)
    subject = AccountGrantSubject(await account(migrated_session_factory))
    for pattern in ("build.**", "tag.**", "record.**"):
        await admin(actor=OWNER.effective).grant(subject=subject, pattern=pattern)

    first = await admin(actor=OWNER.effective).audit_page(page_size=2, selector=FIRST_PAGE)
    assert [entry.pattern for entry in first.items] == ["record.**", "tag.**"]
    assert first.total == 3
    assert first.next is not None
    rest = await admin(actor=OWNER.effective).audit_page(page_size=2, selector=first.next.selector())
    assert [entry.pattern for entry in rest.items] == ["build.**"]


async def test_grouped_changes_save_exactly_what_was_previewed(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    admin = administration(migrated_session_factory)(actor=OWNER.effective)
    subject = AccountGrantSubject(await account(migrated_session_factory))
    role = await admin.create_role(slug="helper", name="Helper", rank=3)
    await admin.grant(subject=subject, pattern=NODE)

    # Building up the role first shows that later steps see earlier ones.
    reviewer = await admin.create_role(slug="reviewer", name="Reviewer", rank=2)
    changes = (
        SetRolePattern(reviewer.id, "build.submission.*", PatternMode.INCLUDE),
        SetRoleInclude(role.id, reviewer.id, included=True),
        AssignRole(subject, role.id),
        RemoveGrant(subject, NODE),
    )
    preview = await admin.preview(changes)
    (effect,) = preview.effects
    assert "build.submission.reject" in effect.gained
    assert effect.lost == ()
    assert [decision.node for decision in effect.kept] == [NODE]
    assert await admin.assignments_for(filters=PermissionSubjectFilters.for_subject(subject.account_id)) == ()

    await admin.apply(changes, revision=preview.revision)
    (held,) = await admin.holders(NODE)
    assert held[0].subject == subject
    assert held[1].decisive_rule is not None
    assert held[1].decisive_rule.role_id == role.id

    with pytest.raises(ConflictError):
        await admin.apply((SetGrant(subject, "tag.**"),), revision=preview.revision)
