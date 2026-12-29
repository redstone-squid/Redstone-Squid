"""Starboard refresh coalescing, owned task lifetimes, and recounts."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast, override
from unittest.mock import AsyncMock, Mock

import anyio
import discord

from squid.bot.app import MessageLookup
from squid.bot.starboard.cog import StarboardCog
from squid.bot.starboard.debounce import EntryDebouncer, EntryKey
from squid.core.actors import ActingContext, Actor, UserActor, current_acting_context
from squid.core.posts.application import PostService
from squid.core.starboard.application import StarboardService
from squid.core.starboard.models import OriginMessage
from squid.runtime import BackgroundTaskSupervisor
from squid_ui.ext.discord.testing import AsyncCallRecorder, MessageHarness
from tests.support.discord import FakeClient
from tests.support.services import bot_application


class RecountService(StarboardService):
    def __init__(self, relevance: Any, recount: Any) -> None:
        self.relevant_emojis = AsyncCallRecorder(callback=relevance)
        self.recount = AsyncCallRecorder(callback=recount)
        self.list_for_guild = AsyncCallRecorder(result=(SimpleNamespace(id=7),))


class ScheduledEntries(EntryDebouncer):
    def __init__(self, scheduled: list[EntryKey]) -> None:
        self.scheduled = scheduled

    @override
    def schedule(self, key: EntryKey) -> None:
        self.scheduled.append(key)


async def test_debouncer_coalesces_each_key() -> None:
    calls: list[EntryKey] = []

    async def callback(key: EntryKey) -> None:
        await anyio.lowlevel.checkpoint()
        calls.append(key)

    async with BackgroundTaskSupervisor().running() as supervisor:
        debouncer = EntryDebouncer(callback, supervisor, delay=0)
        debouncer.schedule((1, 2))
        debouncer.schedule((1, 3))
        debouncer.schedule((1, 2))
        debouncer.schedule((1, 2))
        await debouncer.drain()

    assert sorted(calls) == [(1, 2), (1, 3)]


async def test_activity_during_refresh_runs_once_more_with_latest_state() -> None:
    started = anyio.Event()
    release = anyio.Event()
    current = 1
    published: list[int] = []

    async def callback(key: EntryKey) -> None:
        value = current
        if not published:
            started.set()
            await release.wait()
        published.append(value)

    async with BackgroundTaskSupervisor().running() as supervisor:
        debouncer = EntryDebouncer(callback, supervisor, delay=0)
        debouncer.schedule((1, 2))
        with anyio.fail_after(1):
            await started.wait()
            current = 2
            debouncer.schedule((1, 2))
            current = 3
            debouncer.schedule((1, 2))
            release.set()
            await debouncer.drain()

        assert published == [1, 3]
        current = 4
        debouncer.schedule((1, 2))
        await debouncer.drain()

    assert published == [1, 3, 4]


async def test_close_settles_inflight_refresh_and_cancels_pending_work() -> None:
    calls: list[EntryKey] = []
    started = anyio.Event()
    finished = anyio.Event()

    async def callback(key: EntryKey) -> None:
        calls.append(key)
        started.set()
        try:
            await anyio.sleep_forever()
        finally:
            finished.set()

    async with BackgroundTaskSupervisor().running() as supervisor:
        debouncer = EntryDebouncer(callback, supervisor, delay=0)
        debouncer.schedule((1, 2))
        with anyio.fail_after(1):
            await started.wait()
            debouncer.schedule((1, 2))
            debouncer.schedule((1, 3))
            await debouncer.close()

        assert finished.is_set()
        debouncer.schedule((1, 4))
        await debouncer.close()
        await anyio.lowlevel.checkpoint()

    assert calls == [(1, 2)]


async def test_failed_refresh_does_not_block_other_keys_or_later_attempts() -> None:
    calls: list[EntryKey] = []
    started = anyio.Event()
    release = anyio.Event()

    async def callback(key: EntryKey) -> None:
        calls.append(key)
        if key == (1, 2) and not started.is_set():
            started.set()
            await release.wait()
            raise RuntimeError("Discord unavailable")

    async with BackgroundTaskSupervisor().running() as supervisor:
        debouncer = EntryDebouncer(callback, supervisor, delay=0)
        debouncer.schedule((1, 2))
        debouncer.schedule((1, 3))
        with anyio.fail_after(1):
            await started.wait()
            debouncer.schedule((1, 2))
            release.set()
            await debouncer.drain()

    assert sorted(calls) == [(1, 2), (1, 2), (1, 3)]


async def test_recount_reads_relevant_reactions_from_humans_with_their_roles() -> None:
    """Starboard emojis on the source and its posts count, bots are skipped, and members who left are dropped."""

    class Reaction:
        def __init__(self, emoji: str, users: list[SimpleNamespace]) -> None:
            self.emoji = emoji
            self._users = users

        async def users(self, *, limit: None) -> AsyncIterator[SimpleNamespace]:
            for user in self._users:
                yield user

    cached = SimpleNamespace(id=1, roles=[SimpleNamespace(id=50)])
    fetched = SimpleNamespace(id=2, roles=[])
    guild = SimpleNamespace(id=10)
    starred_the_post = SimpleNamespace(id=4, roles=[])
    members = Mock(resolve=AsyncMock(return_value={1: cached, 2: fetched, 3: None, 4: starred_the_post}))
    mirror = SimpleNamespace(
        reactions=[Reaction("⭐", [SimpleNamespace(id=4, bot=False), SimpleNamespace(id=9, bot=True)])]
    )
    posts = Mock(
        spec=PostService, list_for_resource=AsyncMock(return_value=[SimpleNamespace(channel_id=31, message_id=200)])
    )
    message = MessageHarness(message_id=100, channel_id=30).source
    message.guild = guild
    message.author = SimpleNamespace(id=40, bot=False)
    message.created_at = datetime.now(UTC)
    message.attachments = []
    message.embeds = []
    message.reactions = [
        Reaction("⭐", [SimpleNamespace(id=1, bot=False), SimpleNamespace(id=9, bot=True)]),
        Reaction("⭐", [SimpleNamespace(id=2, bot=False), SimpleNamespace(id=3, bot=False)]),
        Reaction("👍", [SimpleNamespace(id=1, bot=False)]),
    ]
    recounts: list[tuple[int, tuple[tuple[Actor, str], ...]]] = []
    scheduled: list[EntryKey] = []

    async def relevant_emojis(guild_id: int) -> frozenset[str]:
        return frozenset({"⭐"})

    async def recount(
        origin: OriginMessage, reactions: tuple[tuple[Actor, str], ...], *, channels: tuple[int, ...]
    ) -> tuple[EntryKey]:
        assert channels == (30, 29), "a thread is read through its parent too"
        recounts.append((origin.id, reactions))
        return ((7, origin.id),)

    cog = cast(Any, StarboardCog).__new__(StarboardCog)
    cog.bot = FakeClient.serving(
        bot_application(starboards=RecountService(relevant_emojis, recount), posts=posts),
        members=members,
        lookup_message=AsyncMock(return_value=MessageLookup(cast(Any, mirror))),
        get_or_fetch_messageable_channel=AsyncMock(return_value=Mock(spec=discord.Thread, id=30, parent_id=29)),
    )
    cog._debouncer = ScheduledEntries(scheduled)

    with current_acting_context.set(ActingContext.worker("discord.recount")):
        assert await cog.recount(message) == ((7, 100),)

    assert recounts == [
        (
            100,
            (
                (UserActor(discord_user_id=4, guild_id=10, discord_role_ids=frozenset()), "⭐"),
                (UserActor(discord_user_id=1, guild_id=10, discord_role_ids=frozenset({50})), "⭐"),
                (UserActor(discord_user_id=2, guild_id=10, discord_role_ids=frozenset()), "⭐"),
            ),
        )
    ]
    assert scheduled == [(7, 100)]


async def test_recount_of_a_message_outside_a_guild_counts_nothing() -> None:
    cog = cast(Any, StarboardCog).__new__(StarboardCog)
    # A direct message has no starboards, so neither the service nor Discord should be asked.
    cog.service = None

    assert await cog.recount(MessageHarness(guild_id=None).source) == ()
