"""Reconcile desired posts across configured channels.

Cover redelivery, recovery after partial publication, and removal of unwanted posts.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, cast, override

import discord
import pytest
from whenever import Instant

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.app import MessageLookup, RedstoneSquid
from squid.bot.posts.reconciler import PostReconciler
from squid.bot.posts.renderer import DesiredPost
from squid.bot.posts.submission_renderer import SubmissionStatusRenderer
from squid.core.messages.application import MessageService
from squid.core.messages.domain import MessageSnapshot
from squid.core.posts.application import PostService
from squid.core.posts.domain import ResourceKind, Surface
from squid.core.posts.models import DiscordPost, DiscordPostSend
from tests.support.discord import serve
from tests.support.services import bot_application
from tests.support.settings import RuntimeSettingsStub

GUILD = 500


@dataclass(frozen=True)
class MessageFlags:
    components_v2: bool = True


@dataclass(frozen=True)
class HttpResponse:
    status: int
    reason: str


@dataclass
class FakeMessage:
    id: int
    channel_id: int
    edits: list[object] = field(default_factory=list)
    deleted: bool = False
    components: list[_Identified] = field(default_factory=list)

    @property
    def channel(self) -> Any:
        return _Identified(self.channel_id)

    @property
    def guild(self) -> Any:
        return _Identified(GUILD)

    @property
    def author(self) -> Any:
        return _Identified(999)

    content: str = ""
    flags: MessageFlags = field(default_factory=MessageFlags)

    async def edit(self, **kwargs: object) -> FakeMessage:
        self.edits.append(kwargs.get("view"))
        return self

    async def delete(self) -> None:
        self.deleted = True

    @property
    def created_at(self) -> datetime:
        return datetime(2026, 8, 15, tzinfo=UTC)


@dataclass
class _Identified:
    id: int

    def to_dict(self) -> dict[str, int]:
        return {"id": self.id}


class FakeChannel:
    """A channel that hands out message ids and remembers what was sent."""

    _next_id = 1000

    def __init__(self, channel_id: int, *, explode: bool = False) -> None:
        self.id = channel_id
        self.explode = explode
        self.lose_response = False
        self.sent: list[object] = []
        self.messages: dict[int, FakeMessage] = {}

    async def send(self, *, files: object, view: Any, allowed_mentions: object, nonce: str) -> FakeMessage:
        del files, allowed_mentions
        if self.explode:
            msg = "discord is down"
            raise RuntimeError(msg)
        FakeChannel._next_id += 1
        message = FakeMessage(id=FakeChannel._next_id, channel_id=self.id)
        marker = view.children[0].id
        assert nonce == f"squid-post-{marker}"
        message.components = [_Identified(marker)]
        self.messages[message.id] = message
        self.sent.append(view)
        if self.lose_response:
            self.lose_response = False
            raise TimeoutError("response lost")
        return message

    async def history(self, **kwargs: object):
        for message in self.messages.values():
            yield message

    async def fetch_message(self, message_id: int) -> FakeMessage:
        try:
            return self.messages[message_id]
        except KeyError:
            # discord.py only reads `status` and `reason` off the response here.
            response = cast(Any, HttpResponse(status=404, reason="Not Found"))
            raise discord.NotFound(response, "Unknown Message") from None


class FakePosts(PostService):
    """Enforce one live post per resource and channel in memory."""

    def __init__(self) -> None:
        self.posts: dict[int, DiscordPost] = {}
        self.sends: dict[int, DiscordPostSend] = {}
        self.next_id = 1048576

    @override
    async def start_send(
        self, *, resource_kind: ResourceKind, resource_key: str, channel_id: int, surface: Surface, generation: int
    ) -> DiscordPostSend:
        previous = self.sends.get(channel_id)
        send = DiscordPostSend(
            resource_kind=resource_kind,
            resource_key=resource_key,
            channel_id=channel_id,
            surface=surface,
            generation=generation,
        )
        send.id = previous.id if previous else self.next_id
        self.next_id += 1
        send.started_at = Instant.now()
        self.sends[channel_id] = send
        return send

    @override
    async def unfinished_sends(self, resource_kind: ResourceKind, resource_key: str) -> Sequence[DiscordPostSend]:
        return [s for s in self.sends.values() if s.resource_kind == resource_kind and s.resource_key == resource_key]

    @override
    async def finish_send(self, send: DiscordPostSend, message: MessageSnapshot | None) -> None:
        if self.sends.pop(send.channel_id, None) is not None and message is not None:
            await self.record(
                message_id=message.id,
                channel_id=send.channel_id,
                resource_kind=send.resource_kind,
                resource_key=send.resource_key,
                surface=send.surface,
                applied_revision=send.generation,
            )

    @override
    async def list_for_resource(self, resource_kind: ResourceKind, resource_key: str) -> Sequence[DiscordPost]:
        return [
            post
            for post in self.posts.values()
            if post.resource_kind == resource_kind and post.resource_key == resource_key
        ]

    @override
    async def record(
        self,
        *,
        message_id: int,
        channel_id: int,
        resource_kind: ResourceKind,
        resource_key: str,
        surface: Surface,
        applied_revision: int,
    ) -> None:
        clash = [
            post
            for post in self.posts.values()
            if post.resource_kind == resource_kind
            and post.resource_key == resource_key
            and post.channel_id == channel_id
            and post.is_live
        ]
        if clash:
            msg = "a live post already exists for this resource and channel"
            raise AssertionError(msg)
        self.posts[message_id] = DiscordPost(
            message_id=message_id,
            channel_id=channel_id,
            resource_kind=resource_kind,
            resource_key=resource_key,
            surface=surface,
            applied_revision=applied_revision,
        )

    @override
    async def mark_rendered(self, message_id: int, applied_revision: int) -> None:
        post = self.posts[message_id]
        if post.applied_revision < applied_revision:
            self.posts[message_id] = DiscordPost(
                message_id=post.message_id,
                channel_id=post.channel_id,
                resource_kind=post.resource_kind,
                resource_key=post.resource_key,
                surface=post.surface,
                applied_revision=applied_revision,
            )

    @override
    async def suppress(self, message_id: int) -> bool:
        post = self.posts.get(message_id)
        if post is None or not post.is_live:
            return False
        self.posts[message_id] = DiscordPost(
            message_id=post.message_id,
            channel_id=post.channel_id,
            resource_kind=post.resource_kind,
            resource_key=post.resource_key,
            surface=post.surface,
            applied_revision=post.applied_revision,
            suppressed_at=Instant.now(),
        )
        return True

    @override
    async def forget(self, message_id: int) -> None:
        self.posts.pop(message_id, None)


class FakeMessages(MessageService):
    def __init__(self) -> None:
        self.observed: list[int] = []
        self.deleted: list[int] = []

    @override
    async def observe(self, snapshot: MessageSnapshot) -> None:
        self.observed.append(snapshot.id)

    @override
    async def mark_deleted(self, message_id: int) -> bool:
        self.deleted.append(message_id)
        return True


class FakeRenderer:
    """Supply desired channels; None represents a resource that no longer exists."""

    resource_kind: ResourceKind = "build"

    def __init__(self, channels: Sequence[FakeChannel] | None, *, repost_if_deleted: bool = False) -> None:
        self.channels = channels
        self.repost_if_deleted = repost_if_deleted
        self.after_send_calls: list[int] = []

    async def desired(self, resource_key: str) -> Sequence[DesiredPost] | None:
        del resource_key
        if self.channels is None:
            return None
        return [
            DesiredPost(
                channel_id=channel.id,
                guild_id=GUILD,
                surface="build_card",
                payload=sd.render_static([sl.paragraph("card")]),
            )
            for channel in self.channels
        ]

    async def after_send(self, resource_key: str, message: Any) -> None:
        del resource_key
        self.after_send_calls.append(message.id)


class FakeBot:
    def __init__(self, channels: Sequence[FakeChannel]) -> None:
        self.user = _Identified(999)
        self.channels = {channel.id: channel for channel in channels}
        self.application = bot_application(posts=FakePosts(), messages=FakeMessages(), settings=RuntimeSettingsStub())
        serve(self, self.application)

    async def lookup_message(self, channel_id: int, message_id: int) -> MessageLookup:
        channel = self.channels.get(channel_id)
        if channel is None:
            return MessageLookup(None)
        message = channel.messages.get(message_id)
        return MessageLookup(cast(discord.Message | None, message), gone=message is None)

    async def get_or_fetch_messageable_channel(
        self, channel_id: int, *, raise_if_forbidden: bool = False
    ) -> FakeChannel | None:
        return self.channels.get(channel_id)


def _reconciler(channels: Sequence[FakeChannel], renderer: FakeRenderer) -> Any:
    return PostReconciler(FakeBot(channels), [renderer])  # type: ignore[arg-type]


async def test_publishes_to_every_configured_channel() -> None:
    channels = [FakeChannel(1), FakeChannel(2)]
    renderer = FakeRenderer(channels)
    reconciler = _reconciler(channels, renderer)

    await reconciler.reconcile("build", "42", 7)

    assert [len(channel.sent) for channel in channels] == [1, 1]
    assert len(reconciler.bot.application.posts.posts) == 2
    assert sorted(renderer.after_send_calls) == sorted(reconciler.bot.application.posts.posts)


async def test_reconciling_twice_does_not_publish_again() -> None:
    """The job queue is at-least-once, so a repeat run must not duplicate the card."""
    channels = [FakeChannel(1), FakeChannel(2)]
    reconciler = _reconciler(channels, FakeRenderer(channels))

    await reconciler.reconcile("build", "42", 7)
    await reconciler.reconcile("build", "42", 8)

    assert [len(channel.sent) for channel in channels] == [1, 1]


async def test_inference_status_refresh_removes_legacy_posts_without_sending_new_ones() -> None:
    channel = FakeChannel(1)
    source = FakeMessage(1, channel.id)
    legacy_status = FakeMessage(2, channel.id)
    channel.messages = {source.id: source, legacy_status.id: legacy_status}
    bot = FakeBot([channel])
    await bot.application.posts.record(
        message_id=legacy_status.id,
        channel_id=channel.id,
        resource_kind="inference_run",
        resource_key="42",
        surface="submission_status",
        applied_revision=1,
    )
    renderer = SubmissionStatusRenderer(cast(RedstoneSquid, bot))
    reconciler = PostReconciler(cast(RedstoneSquid, bot), [renderer])

    await reconciler.reconcile("inference_run", "42", 2)
    await reconciler.reconcile("inference_run", "42", 3)

    assert legacy_status.deleted
    assert not source.deleted
    assert channel.sent == []
    assert await bot.application.posts.list_for_resource("inference_run", "42") == []


async def test_a_partial_failure_is_repaired_by_posting_only_the_missing_channel() -> None:
    channels = [FakeChannel(1), FakeChannel(2, explode=True)]
    reconciler = _reconciler(channels, FakeRenderer(channels))

    with pytest.raises(RuntimeError, match="discord is down"):
        await reconciler.reconcile("build", "42", 7)
    assert len(channels[0].sent) == 1

    channels[1].explode = False
    await reconciler.reconcile("build", "42", 7)

    assert [len(channel.sent) for channel in channels] == [1, 1]


async def test_a_newer_generation_edits_rather_than_reposts() -> None:
    channels = [FakeChannel(1)]
    reconciler = _reconciler(channels, FakeRenderer(channels))
    await reconciler.reconcile("build", "42", 7)
    posted = next(iter(channels[0].messages.values()))

    await reconciler.reconcile("build", "42", 9)

    assert len(channels[0].sent) == 1
    assert len(posted.edits) == 1


async def test_an_already_current_post_is_not_edited() -> None:
    """A current generation skips the Discord edit."""
    channels = [FakeChannel(1)]
    reconciler = _reconciler(channels, FakeRenderer(channels))
    await reconciler.reconcile("build", "42", 7)
    posted = next(iter(channels[0].messages.values()))

    await reconciler.reconcile("build", "42", 7)

    assert posted.edits == []


async def test_a_vanished_resource_removes_every_post() -> None:
    channels = [FakeChannel(1), FakeChannel(2)]
    renderer = FakeRenderer(channels)
    reconciler = _reconciler(channels, renderer)
    await reconciler.reconcile("build", "42", 7)
    posted = [message for channel in channels for message in channel.messages.values()]

    renderer.channels = None
    await reconciler.reconcile("build", "42", 8)

    assert all(message.deleted for message in posted)
    assert reconciler.bot.application.posts.posts == {}


async def test_a_channel_that_is_no_longer_wanted_loses_its_post() -> None:
    channels = [FakeChannel(1), FakeChannel(2)]
    renderer = FakeRenderer(channels)
    reconciler = _reconciler(channels, renderer)
    await reconciler.reconcile("build", "42", 7)
    dropped = next(iter(channels[1].messages.values()))

    renderer.channels = [channels[0]]
    await reconciler.reconcile("build", "42", 8)

    assert dropped.deleted is True
    assert [post.channel_id for post in reconciler.bot.application.posts.posts.values()] == [1]


async def test_a_hand_deleted_post_stays_deleted_by_default() -> None:
    """Removing a build card is a moderator decision, not damage to repair."""
    channels = [FakeChannel(1)]
    reconciler = _reconciler(channels, FakeRenderer(channels))
    await reconciler.reconcile("build", "42", 7)
    posted = next(iter(channels[0].messages.values()))
    del channels[0].messages[posted.id]

    await reconciler.reconcile("build", "42", 8)

    assert len(channels[0].sent) == 1


async def test_a_hand_deleted_post_returns_when_the_renderer_asks() -> None:
    """A starboard entry is a mirror, so it is restored rather than left missing."""
    channels = [FakeChannel(1)]
    reconciler = _reconciler(channels, FakeRenderer(channels, repost_if_deleted=True))
    await reconciler.reconcile("build", "42", 7)
    posted = next(iter(channels[0].messages.values()))
    del channels[0].messages[posted.id]

    await reconciler.reconcile("build", "42", 8)

    assert len(channels[0].sent) == 2


async def test_an_unreachable_retired_post_is_tracked_until_deletion() -> None:
    channel = FakeChannel(1)
    renderer = FakeRenderer([channel])
    reconciler = _reconciler([channel], renderer)
    await reconciler.reconcile("build", "42", 1)
    posted = next(iter(channel.messages.values()))
    renderer.channels = None
    reconciler.bot.channels.clear()

    with pytest.raises(RuntimeError, match="Cannot verify Discord message"):
        await reconciler.reconcile("build", "42", 2)
    assert posted.id in reconciler.bot.application.posts.posts

    reconciler.bot.channels[channel.id] = channel
    await reconciler.reconcile("build", "42", 2)
    assert posted.deleted
    assert posted.id not in reconciler.bot.application.posts.posts


@pytest.mark.parametrize("retire", [False, True])
async def test_uncertain_send_is_recovered_before_reconciling_new_generation(retire: bool) -> None:
    channel = FakeChannel(1)
    channel.lose_response = True
    renderer = FakeRenderer([channel])
    reconciler = _reconciler([channel], renderer)
    with pytest.raises(TimeoutError, match="response lost"):
        await reconciler.reconcile("build", "42", 1)
    assert not reconciler.bot.application.posts.posts
    message = next(iter(channel.messages.values()))
    if retire:
        renderer.channels = None
    await reconciler.reconcile("build", "42", 2)
    assert len(channel.sent) == 1
    assert message.deleted == retire
    assert (message.id in reconciler.bot.application.posts.posts) != retire
    assert not reconciler.bot.application.posts.sends


async def test_an_uncertain_send_to_a_deleted_destination_is_released() -> None:
    channel = FakeChannel(1)
    channel.lose_response = True
    renderer = FakeRenderer([channel])
    reconciler = _reconciler([channel], renderer)
    with pytest.raises(TimeoutError):
        await reconciler.reconcile("build", "42", 1)
    reconciler.bot.channels.clear()
    await reconciler.reconcile("build", "42", 2)
    assert not reconciler.bot.application.posts.sends


async def test_resource_deletion_forgets_previously_suppressed_posts() -> None:
    channel = FakeChannel(1)
    renderer = FakeRenderer([channel])
    reconciler = _reconciler([channel], renderer)
    await reconciler.reconcile("build", "42", 1)
    channel.messages.clear()
    await reconciler.reconcile("build", "42", 2)
    renderer.channels = None
    await reconciler.reconcile("build", "42", 3)
    assert not reconciler.bot.application.posts.posts
