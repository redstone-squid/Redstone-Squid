"""In-memory publication registry for Discord delivery tests."""

from collections.abc import Sequence
from typing import override

from whenever import Instant

from squid.core.messages.domain import MessageSnapshot
from squid.core.posts.application import PostService
from squid.core.posts.domain import PostReference, ResourceKind, Surface
from squid.core.posts.models import DiscordPost, DiscordPostSend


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
    async def resolve(self, message_id: int) -> PostReference | None:
        post = self.posts.get(message_id)
        if post is None:
            return None
        return PostReference(message_id, post.resource_kind, post.resource_key, post.surface)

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
