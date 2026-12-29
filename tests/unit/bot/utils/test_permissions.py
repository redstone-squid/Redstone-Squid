"""Discord-facing permission checks over the node engine."""

from dataclasses import dataclass
from typing import cast, override
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord.ext.commands import Context

import squid_ui as ui
from squid.bot.actors import AccountIdCache, DiscordActorResolver
from squid.bot.app import RedstoneSquid
from squid.bot.utils.permissions import (
    PermissionNodeRequired,
    requires,
    requires_grant,
)
from squid.core.accounts.application import AccountService
from squid.core.accounts.domain import IdentityProvider
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.ports import PermissionSubject, SubjectRecords
from squid.core.permissions.domain import BUILTIN_ROLES_BY_KEY
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_EDIT
from squid.core.permissions.models import PermissionGrant, PermissionRole, PermissionRoleAssignment
from squid.runtime import BotApplication
from squid_ui.ext.discord import Request
from squid_ui.testing import RecordingResponder, press_event
from tests.support.discord import serve
from tests.support.grants import grants
from tests.support.permissions import permission_uow_factory
from tests.support.services import bot_application

BUILTIN_ROWS = tuple(
    PermissionRole(id=index + 1, slug=role.key, guild_id=None, builtin_key=role.key, rank=role.rank, protected=True)
    for index, role in enumerate(BUILTIN_ROLES_BY_KEY.values())
)
ROLE_ID = {row.builtin_key: row.id for row in BUILTIN_ROWS}


class FakeAccountService(AccountService):
    def __init__(self) -> None:
        self.lookups = 0

    @override
    async def account_id_for_identity(self, provider: IdentityProvider, subject: str) -> int:
        assert provider is IdentityProvider.DISCORD
        self.lookups += 1
        return int(subject)


class FakePermissionStore:
    def __init__(
        self, *, grants: tuple[PermissionGrant, ...] = (), assignments: tuple[PermissionRoleAssignment, ...] = ()
    ) -> None:
        self.grants = grants
        self.assignments = assignments
        self.reads = 0

    async def load_for_subject(self, subject: PermissionSubject) -> SubjectRecords:
        self.reads += 1
        return SubjectRecords(
            subject=subject, epoch=1, roles=BUILTIN_ROWS, grants=self.grants, assignments=self.assignments
        )

    async def epoch(self) -> int:
        return 1


@dataclass(frozen=True)
class Role:
    id: int


class Guild:
    def __init__(self, guild_id: int, owner_id: int) -> None:
        self.id = guild_id
        self.owner_id = owner_id
        self.member: discord.Member | None = None

    def get_member(self, user_id: int) -> discord.Member | None:
        return self.member if self.member is not None and self.member.id == user_id else None


class Bot:
    def __init__(self, *, owner_id: int, application: BotApplication, guild: Guild) -> None:
        self.owner_id = owner_id
        self.owner_ids = None
        self.application = application
        serve(self, application)
        self.account_ids = AccountIdCache()
        self.actors = DiscordActorResolver(cast(RedstoneSquid, self))
        self.guild = guild

    def get_guild(self, server_id: int) -> Guild | None:
        return self.guild if server_id == self.guild.id else None

    async def is_owner(self, user: object) -> bool:
        return getattr(user, "id", None) == self.owner_id


@dataclass
class ContextRecord:
    bot: RedstoneSquid
    author: discord.Member
    guild: Guild


def _member(user_id: int, guild: Guild, **permissions: bool) -> discord.Member:
    """A stand-in that passes `isinstance(..., discord.Member)`.

    Actor building keys off that check to decide whether there are roles and a
    guild to consider, so a plain namespace would silently produce an empty
    subject and prove nothing.
    """
    guild_permissions = discord.Permissions.none()
    guild_permissions.update(**permissions)
    member = Mock(spec=discord.Member)
    member.id = user_id
    member.guild = guild
    member.guild_permissions = guild_permissions
    member.roles = [Role(id=30)]
    return member


def _bot(
    *,
    owner_id: int = 1,
    member_id: int | None = None,
    store: FakePermissionStore | None = None,
) -> tuple[RedstoneSquid, Guild]:
    guild = Guild(guild_id=100, owner_id=2)
    member = _member(member_id, guild) if member_id is not None else None
    guild.member = member
    application = bot_application(
        accounts=FakeAccountService(),
        permissions=PermissionService(uow_factory=permission_uow_factory(store or FakePermissionStore())),
    )
    bot = Bot(owner_id=owner_id, application=application, guild=guild)
    return cast(RedstoneSquid, bot), guild


def _context(bot: RedstoneSquid, guild: Guild, author: discord.Member) -> Context[RedstoneSquid]:
    return cast(Context[RedstoneSquid], ContextRecord(bot=bot, author=author, guild=guild))


class TestRequires:
    async def test_a_granted_node_passes(self) -> None:
        store = FakePermissionStore(
            assignments=(PermissionRoleAssignment(role_id=ROLE_ID["trusted"], subject_account_id=8),),
        )
        bot, guild = _bot(member_id=8, store=store)
        context = _context(bot, guild, _member(8, guild))

        assert await requires("build.schematic.measure_timing").predicate(context)

    async def test_a_missing_node_names_itself(self) -> None:
        bot, guild = _bot(member_id=8)
        context = _context(bot, guild, _member(8, guild))

        with pytest.raises(PermissionNodeRequired) as raised:
            await requires("build.submission.approve").predicate(context)

        assert raised.value.nodes == ("build.submission.approve",)
        assert raised.value.forbidden is False

    async def test_any_mode_passes_on_one_held_node(self) -> None:
        store = FakePermissionStore(
            assignments=(PermissionRoleAssignment(role_id=ROLE_ID["trusted"], subject_account_id=8),),
        )
        bot, guild = _bot(member_id=8, store=store)
        context = _context(bot, guild, _member(8, guild))

        assert await requires("build.submission.approve", "build.schematic.measure_timing", mode="any").predicate(
            context
        )


async def test_editor_actor_refreshes_discord_roles_and_bypasses_identity_cache() -> None:
    bot, guild = _bot(member_id=8)
    old_member = _member(8, guild, administrator=True)
    current_member = _member(8, guild)
    cast(Mock, current_member).roles = []
    live_guild = Mock(spec=discord.Guild)
    live_guild.id = guild.id
    live_guild.fetch_member = AsyncMock(return_value=current_member)
    request = Mock(spec=Request)
    request.client = bot
    request.guild = live_guild
    request.user = old_member
    await bot.account_ids.resolve(lambda: bot.current_application().accounts, 8)
    first = await bot.actors.resolve(request, refresh=True)
    second = await bot.actors.resolve(request, refresh=True)
    assert first.discord_role_ids == frozenset()
    assert not first.discord_guild_admin
    assert second.account_id == 8
    assert live_guild.fetch_member.await_count == 2
    assert cast(FakeAccountService, bot.current_application().accounts).lookups == 3


class _GuardedScreen:
    def __init__(self, held: bool) -> None:
        self.grants = grants(BUILD_SUBMISSION_EDIT, current=held)
        self.ran: list[int] = []

    @requires_grant(BUILD_SUBMISSION_EDIT, denied="No editing.")
    async def edit(self, revision: int, event: ui.PressEvent) -> None:
        self.ran.append(revision)


@pytest.mark.parametrize("held", [True, False])
async def test_requires_grant_rechecks_before_running_the_handler(held: bool) -> None:
    screen = _GuardedScreen(held)
    responder = RecordingResponder()

    await screen.edit(3, press_event(responder=responder))

    assert screen.ran == ([3] if held else [])
    assert [text for text, _ in responder.notices] == ([] if held else ["No editing."])
