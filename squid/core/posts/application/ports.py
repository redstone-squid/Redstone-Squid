"""Bot-owned Discord post application ports."""

from collections.abc import Sequence
from typing import Protocol

from squid.core.messages.application.ports import MessageUnitOfWork
from squid.core.posts.domain import PostReference, ResourceKind, Surface
from squid.core.posts.models import DiscordPost, DiscordPostSend


class PostRepository(Protocol):
    """Store posts and track which resource each message displays."""

    async def start_send(
        self, *, resource_kind: ResourceKind, resource_key: str, channel_id: int, surface: Surface, generation: int
    ) -> DiscordPostSend: ...

    async def unfinished_sends(self, resource_kind: ResourceKind, resource_key: str) -> Sequence[DiscordPostSend]: ...

    async def discard_send(self, send_id: int) -> bool: ...

    async def record(
        self,
        *,
        message_id: int,
        channel_id: int,
        resource_kind: ResourceKind,
        resource_key: str,
        surface: Surface,
        applied_revision: int,
    ) -> None: ...

    async def list_for_resource(self, resource_kind: ResourceKind, resource_key: str) -> Sequence[DiscordPost]: ...

    async def resolve(self, message_id: int) -> PostReference | None: ...

    async def mark_rendered(self, message_id: int, applied_revision: int) -> None: ...

    async def mark_applied(self, resource_kind: ResourceKind, resource_key: str, generation: int) -> None: ...

    async def suppress(self, message_id: int) -> bool: ...

    async def forget(self, message_id: int) -> None: ...


class PostUnitOfWork(MessageUnitOfWork, Protocol):
    """Transaction and repositories used by PostService."""

    @property
    def posts(self) -> PostRepository: ...
