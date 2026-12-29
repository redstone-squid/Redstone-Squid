"""PermissionService: assembling stored rows into resolver rules."""

from dataclasses import replace

import pytest

from squid.core.actors import UserActor
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.cache import SubjectRuleCache
from squid.core.permissions.application.ports import PermissionSubject, SubjectRecords
from squid.core.permissions.domain import BUILTIN_ROLES_BY_KEY, Effect, Origin, Reason
from squid.core.permissions.errors import PermissionDeniedError
from squid.core.permissions.models import PermissionGrant, PermissionRole, PermissionRoleAssignment
from tests.support.permissions import permission_uow_factory

GUILD = 555

BUILTIN_ROWS = tuple(
    PermissionRole(
        id=index + 1,
        slug=role.key,
        guild_id=None,
        builtin_key=role.key,
        rank=role.rank,
        protected=True,
    )
    for index, role in enumerate(BUILTIN_ROLES_BY_KEY.values())
)
ROLE_ID = {row.builtin_key: row.id for row in BUILTIN_ROWS}


class FakeStore:
    """Return the supplied records for any subject and count load calls."""

    def __init__(self, records: SubjectRecords):
        self.records = records
        self.loads = 0

    async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
        self.loads += 1
        return replace(self.records, subject=subject)

    async def epoch(self) -> int:
        return self.records.epoch


def service(
    *,
    roles: tuple[PermissionRole, ...] = BUILTIN_ROWS,
    grants: tuple[PermissionGrant, ...] = (),
    assignments: tuple[PermissionRoleAssignment, ...] = (),
) -> tuple[PermissionService, FakeStore]:
    store = FakeStore(
        SubjectRecords(subject=UserActor(account_id=7), epoch=1, roles=roles, grants=grants, assignments=assignments)
    )
    return PermissionService(uow_factory=permission_uow_factory(store)), store


def widened(key: str, *patterns: str) -> tuple[PermissionRole, ...]:
    """The built-in rows, with stored include patterns added to one of them."""
    return tuple(
        PermissionRole(
            id=row.id,
            slug=row.slug,
            guild_id=row.guild_id,
            builtin_key=row.builtin_key,
            rank=row.rank,
            protected=row.protected,
            includes=patterns if row.builtin_key == key else (),
        )
        for row in BUILTIN_ROWS
    )


async def test_stored_patterns_extend_a_builtin_rather_than_replacing_it() -> None:
    """An operator can widen a built-in live, without a deploy."""
    permissions, _ = service(
        roles=widened("guild-admin", "perm.audit.view"),
        assignments=(PermissionRoleAssignment(role_id=ROLE_ID["guild-admin"], subject_account_id=7),),
    )
    subject = UserActor(account_id=7, guild_id=GUILD)

    assert (await permissions.check(subject, "perm.audit.view")).allowed
    assert (await permissions.check(subject, "settings.server.edit")).allowed


class TestGuildAdminBridge:
    async def test_manage_server_confers_the_guild_nodes(self) -> None:
        permissions, _ = service()
        subject = UserActor(account_id=7, guild_id=GUILD, discord_guild_admin=True)

        assert (await permissions.check(subject, "settings.server.edit")).allowed
        assert not (await permissions.check(subject, "build.submission.approve")).allowed

    async def test_an_explicit_deny_outranks_it(self) -> None:
        """An explicit deny can override the grant derived from Discord's Manage Server permission."""
        permissions, _ = service(
            grants=(PermissionGrant(pattern="settings.server.edit", effect=int(Effect.DENY), subject_account_id=7),),
        )
        subject = UserActor(account_id=7, guild_id=GUILD, discord_guild_admin=True)
        decision = (await permissions.check(subject, "settings.server.edit")).decisions[0]

        assert not decision.allowed
        assert decision.decisive_rule is not None
        assert decision.decisive_rule.origin is Origin.ACCOUNT_GRANT

    async def test_it_cannot_reach_a_global_node_even_if_widened(self) -> None:
        """Storage lets someone add a global pattern; resolution still refuses it."""
        permissions, _ = service(roles=widened("guild-admin", "build.**"))
        subject = UserActor(account_id=7, guild_id=GUILD, discord_guild_admin=True)

        assert not (await permissions.check(subject, "build.submission.approve")).allowed


async def test_an_expired_assignment_stops_applying() -> None:
    from whenever import Instant

    expired = Instant.from_utc(2020, 1, 1)
    permissions, _ = service(
        assignments=(PermissionRoleAssignment(role_id=ROLE_ID["trusted"], subject_account_id=7, expires_at=expired),),
    )

    decision = (
        await permissions.check(UserActor(account_id=7, guild_id=GUILD), "build.schematic.measure_timing")
    ).decisions[0]

    assert decision.reason is Reason.DEFAULT


async def test_transactional_enforcement_rechecks_a_revoked_cached_grant() -> None:
    _, store = service(
        grants=(PermissionGrant(pattern="build.submission.edit", effect=int(Effect.ALLOW), subject_account_id=7),)
    )
    factory = permission_uow_factory(store)
    permissions = PermissionService(uow_factory=factory, cache=SubjectRuleCache())
    actor = UserActor(account_id=7)
    await permissions.require(actor, "build.submission.edit")
    store.records = replace(store.records, epoch=2, grants=())
    async with factory() as uow:
        with pytest.raises(PermissionDeniedError) as denied:
            await permissions.require(actor, "build.submission.edit", uow=uow)
    assert denied.value.public_context["permission_reason"] == "missing_grant"
    assert store.loads == 2


async def test_uncommitted_grants_do_not_enter_the_rule_cache() -> None:
    _, committed = service()
    _, uncommitted = service(
        grants=(PermissionGrant(pattern="build.submission.edit", effect=int(Effect.ALLOW), subject_account_id=7),)
    )
    permissions = PermissionService(uow_factory=permission_uow_factory(committed), cache=SubjectRuleCache())
    actor = UserActor(account_id=7)
    async with permission_uow_factory(uncommitted)() as uow:
        assert (await permissions.check(actor, "build.submission.edit", uow=uow)).allowed
    assert not (await permissions.check(actor, "build.submission.edit")).allowed
    assert committed.loads == uncommitted.loads == 1
