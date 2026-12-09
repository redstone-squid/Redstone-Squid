"""In-memory application data for community command journeys."""

from collections.abc import Mapping, Sequence
from typing import override

from whenever import Instant

from squid.core.diagnostics.application import ErrorReportService
from squid.core.errors import JSONValue
from squid.core.events.application import DomainEventDelivery, DomainEventService
from squid.core.messages.application import MessageService
from squid.core.messages.domain import MessageSnapshot
from squid.core.posts.application import PostService
from squid.core.posts.domain import ResourceKind, Surface
from squid.core.starboard.application import StarboardService
from squid.core.starboard.application.snapshots import StarboardSnapshot
from squid.core.starboard.models import StarboardConfig
from squid.core.tags.application import TagService
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.voting.application import VoteService
from squid.core.voting.domain import (
    DEFAULT_VOTE_MENU,
    EmojiPreset,
    GuildMember,
    PollScope,
    VoteKind,
    VoteMenu,
    VoteSessionSnapshot,
    VoteVisibility,
)
from squid_ui.ext.discord.testing import AsyncCallRecorder
from tests.support.acting import ActorBound
from tests.support.settings import RuntimeSettingsStub


class CommunitySettings(RuntimeSettingsStub):
    @override
    async def get_locale(self, server_id: int) -> str | None:
        return None


class EmptyDomainEvents(DomainEventService):
    def __init__(self) -> None:
        pass

    @override
    async def claim(self, consumer: str, limit: int = 20) -> Sequence[DomainEventDelivery]:
        return ()


class CommunityVotes(ActorBound, VoteService):
    def __init__(self) -> None:
        self.reviews: dict[int, tuple[int, ...]] = {}
        self.cards: dict[int, VoteSessionSnapshot] = {}
        self.deletion_targets: list[tuple[int, int, int, int]] = []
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
        )

    @override
    async def attach_message(self, vote_session_id: int, message_id: int) -> None:
        await self.poll_attachments(vote_session_id, message_id)

    @override
    async def record_members(self, guild_id: int, members: Sequence[GuildMember], *, complete: bool = False) -> None:
        del guild_id, members, complete

    @override
    async def get_session_for_message(self, message_id: int) -> VoteSessionSnapshot | None:
        return self.cards[message_id]

    @override
    async def pending_reviews(self, guild_id: int) -> Sequence[int]:
        return self.reviews[guild_id]

    @override
    async def emoji_preset(self, guild_id: int, kind: VoteKind) -> EmojiPreset:
        return EmojiPreset(guild_id, kind, DEFAULT_VOTE_MENU)

    @override
    async def start_delete_log_vote(
        self,
        *,
        pass_threshold: int,
        fail_threshold: int,
        message_id: int,
        channel_id: int,
        server_id: int,
        menu: VoteMenu = DEFAULT_VOTE_MENU,
    ) -> int:
        actor = self.acting_actor()
        self.deletion_targets.append((actor.require_account_id(), server_id, channel_id, message_id))
        return 42


class VotePosts(PostService):
    def __init__(self) -> None:
        self.cards: dict[str, tuple[int, int]] = {}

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
        assert resource_kind == "vote_session"
        assert surface == "vote_card"
        self.cards[resource_key] = channel_id, message_id

    @override
    async def pending_generation(self, resource_kind: ResourceKind, resource_key: str) -> int | None:
        return None


class ObservedMessages(MessageService):
    def __init__(self) -> None:
        self.observed: list[MessageSnapshot] = []

    @override
    async def observe(self, snapshot: MessageSnapshot) -> None:
        self.observed.append(snapshot)


class Boards(ActorBound, StarboardService):
    def __init__(self) -> None:
        self.boards: dict[int, tuple[StarboardConfig, ...]] = {}

    @override
    async def list_for_guild(self, guild_id: int) -> tuple[StarboardConfig, ...]:
        return self.boards[guild_id]

    @override
    async def snapshot(self, starboard_id: int) -> StarboardSnapshot:
        (board,) = (board for boards in self.boards.values() for board in boards if board.id == starboard_id)
        return StarboardSnapshot.capture(board, {})


class OwnerReports(ErrorReportService):
    def __init__(self) -> None:
        self.failures: dict[str, BaseException] = {}

    @override
    async def record(
        self,
        error: BaseException,
        *,
        correlation_id: str,
        reference: str,
        surface: str,
        origin: str | None = None,
        details: Mapping[str, JSONValue] | None = None,
        log_tail: Sequence[str] = (),
        work_lost: bool = False,
    ) -> None:
        self.failures[reference] = error


class PublishedTags(TagService):
    def __init__(self) -> None:
        pass

    @override
    async def public_definitions(
        self, *, kind: TagSemanticKind | None = None, authority: TagAuthority | None = None, q: str = ""
    ) -> Sequence[TagDefinition]:
        return (
            TagDefinition(
                id=4,
                stable_key="hip-door",
                display_name="Hip door",
                authority=TagAuthority.USER,
                semantic_kind=TagSemanticKind.SHOWCASE,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            ),
        )
