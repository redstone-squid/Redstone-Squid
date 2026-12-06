"""The bot's topic vocabulary and live-build publishing path."""

import asyncio
from typing import override

import anyio
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.app import RedstoneSquid
from squid.bot.posts.reconciler import PostReconciler
from squid.core.actors import ActingContext
from squid.core.posts.application import PostService
from squid.core.posts.domain import ResourceKind
from squid_reactivity import CellAddress, LocalTopicBus, Topic
from squid_ui.ext.discord import Everyone
from squid_ui.ext.discord.testing import delivered_to, message_harness
from tests.support.services import bot_application

pytestmark = [
    pytest.mark.parametrize("discord_worker_context", ["discord.posts"], indirect=True),
    pytest.mark.usefixtures("discord_worker_context"),
]


class Projection(sl.Component):
    """A panel that re-reads its source whenever the build topic is published.

    ``sl.runtime.watch`` records the build topic as a dependency of the loaded value. Publishing
    that topic makes the mounted panel reload the value and schedule a new render.
    """

    def __init__(self, read, changes: Topic) -> None:
        self._changes = changes
        self._read = read

    @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
    async def value(self) -> str:
        self._changes.watch()
        return self._read()

    @override
    def render(self):
        # An atomic resource is still rendered once while pending: that discovery render is
        # how the mount learns the resource exists, and what it reads is what it follows.
        match self.value.status:
            case sl.resources.Ready(value=value):
                return sl.paragraph(value)
            case _:
                return sl.paragraph("loading")


async def _drain_scheduler(scheduler: sd.MessageRootScheduler) -> None:
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(scheduler.run)
        await asyncio.wait_for(scheduler._queue.join(), timeout=1)
        tasks.cancel_scope.cancel()


class PostRecorder(PostService):
    def __init__(self) -> None:
        pass

    @override
    async def pending_generation(
        self, resource_kind: ResourceKind, resource_key: str, *, context: ActingContext
    ) -> int | None:
        assert (resource_kind, resource_key) == ("build", "42")
        return 7


class ReconcileRecorder(PostReconciler[RedstoneSquid]):
    def __init__(self) -> None:
        self.calls: list[tuple[ResourceKind, str, int]] = []

    @override
    async def reconcile(self, resource_kind: ResourceKind, resource_key: str, generation: int) -> None:
        self.calls.append((resource_kind, resource_key, generation))


async def test_one_resource_publish_refreshes_two_panels_without_second_post_writer() -> None:
    bus = LocalTopicBus()
    scheduler = sd.MessageRootScheduler(bus)
    messages = [message_harness(message_id=1), message_harness(message_id=2)]
    source = "before"
    panels = [
        Projection(lambda: source, bus.topic("build", "42")),
        Projection(lambda: source, bus.topic("build", "42")),
    ]

    for panel, message in zip(panels, messages, strict=True):
        message_root = sd.MessageRoot(panel, access=Everyone(), scheduler=scheduler, timeout=None)
        await message_root.send(delivered_to(message))
        assert message_root.followed == (
            CellAddress(message_root.component, "value"),
            bus.topic("build", "42"),
        ), "following includes the resource and the topic its loader read"

    posts = PostRecorder()
    reconciler = ReconcileRecorder()
    bot = RedstoneSquid.__new__(RedstoneSquid)
    bot.topic_bus = bus
    bot.topic_publisher = bus
    application = bot_application(posts=posts)
    bot._open_application = lambda _context: application
    bot.post_reconciler = reconciler
    source = "after"

    await RedstoneSquid.refresh_posts(bot, "build", "42")
    await _drain_scheduler(scheduler)

    assert all("after" in str(message.edit.await_args.kwargs["view"].to_components()) for message in messages)
    assert reconciler.calls == [("build", "42", 7)]
