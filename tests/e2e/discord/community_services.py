"""In-memory application data for community command journeys."""

from collections.abc import Sequence
from typing import override

from whenever import Instant

from squid.core.events.application import DomainEventDelivery, DomainEventService
from squid.core.messages.application import MessageService
from squid.core.messages.domain import MessageSnapshot
from squid.core.starboard.application import StarboardService
from squid.core.voting.application import VoteService
from squid.core.voting.domain import (
    DEFAULT_ANNOUNCEMENT,
    DEFAULT_VOTE_MENU,
    EmojiPreset,
    PollScope,
    ResultAnnouncement,
    RoleWeight,
    VoteKind,
    VoteMenu,
    VoteVisibility,
)
from squid_ui.ext.discord.testing import AsyncCallRecorder
from tests.support.acting import ActorBound


class EmptyDomainEvents(DomainEventService):
    def __init__(self) -> None:
        pass

    @override
    async def claim(self, consumer: str, limit: int = 20) -> Sequence[DomainEventDelivery]:
        return ()


class CommunityVotes(ActorBound, VoteService):
    def __init__(self) -> None:
        self.poll_creations = AsyncCallRecorder(result=42)
        self.poll_attachments = AsyncCallRecorder()

    @override
    async def create_generic_poll(
        self,
        *,
        question: str,
        visibility: VoteVisibility,
        duration_seconds: int,
        menu: VoteMenu,
        guild_id: int | None = None,
        scope: PollScope = PollScope.GUILD,
        publication_channel_id: int | None = None,
        role_weights: Sequence[RoleWeight] = (),
        multiple_choice: bool = False,
        winner_count: int = 1,
        announcement: ResultAnnouncement = DEFAULT_ANNOUNCEMENT,
        description: str = "",
        starts: Instant | None = None,
        replace_schedule: int | None = None,
        now: Instant | None = None,
    ) -> int:
        actor = self.acting_actor()
        return await self.poll_creations(
            author_account_id=actor.require_account_id(),
            question=question,
            visibility=visibility,
            duration_seconds=duration_seconds,
            menu=menu,
            guild_id=guild_id,
            scope=scope,
            publication_channel_id=publication_channel_id,
            role_weights=role_weights,
        )

    @override
    async def attach_message(self, vote_session_id: int, message_id: int) -> None:
        await self.poll_attachments(vote_session_id, message_id)

    @override
    async def emoji_preset(self, guild_id: int, kind: VoteKind) -> EmojiPreset:
        return EmojiPreset(guild_id, kind, DEFAULT_VOTE_MENU)

    @override
    async def list_role_weights(self, guild_id: int, kind: VoteKind) -> Sequence[RoleWeight]:
        return ()


class ObservedMessages(MessageService):
    def __init__(self) -> None:
        self.observed: list[MessageSnapshot] = []

    @override
    async def observe(self, snapshot: MessageSnapshot) -> None:
        self.observed.append(snapshot)


class Boards(ActorBound, StarboardService):
    def __init__(self) -> None:
        pass
