"""Apply starboard policy and commit votes, scores, and configuration changes."""

from collections.abc import Collection
from dataclasses import dataclass
from itertools import batched

from whenever import Instant

from squid.core.actors import Actor, UserActor
from squid.core.errors import AuthorizationError
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import STARBOARD_BOARD_RECOUNT
from squid.core.reactions.application import RoleWeightPolicy
from squid.core.reactions.domain import RoleMultiplier, WeightScope
from squid.core.starboard.application.ports import (
    EntryKey,
    EntryState,
    PendingVote,
    StarboardRepository,
    StarboardUnitOfWork,
    StarredPost,
)
from squid.core.starboard.application.snapshots import StarboardSnapshot
from squid.core.starboard.domain import evaluate_vote
from squid.core.starboard.models import OriginMessage, StarboardConfig
from squid.core.unit_of_work import UnitOfWorkFactory


@dataclass(frozen=True, slots=True)
class StarboardVoteResult:
    """Entry keys needing a refresh and whether the source reaction should be removed."""

    keys: tuple[EntryKey, ...]
    remove_reaction: bool = False


class StarboardService:
    """Evaluate reactions and keep each starboard entry's votes and score together.

    One reaction can affect several boards that watch the source channel. Each
    board applies its own eligibility rules and role/emoji multipliers. Upvotes
    add weight and downvotes subtract it; the repository saves the votes and
    recalculates the score in the same transaction.

    Returned entry keys tell the bot which displays need refreshing. The renderer
    decides whether to create, update, or remove the Discord post from the score
    and the board's publication thresholds.
    """

    def __init__(self, *, uow_factory: UnitOfWorkFactory[StarboardUnitOfWork], actor: Actor) -> None:
        self._actor = actor
        self._uow_factory = uow_factory
        self._permissions = PermissionService(uow_factory=uow_factory)

    @staticmethod
    def _weight_policy(repository: StarboardRepository) -> RoleWeightPolicy:
        # The policy lives for one transaction with the matching boards locked.
        weights: dict[WeightScope, tuple[RoleMultiplier, ...]] = {}

        async def multipliers(scope: WeightScope) -> tuple[RoleMultiplier, ...]:
            if scope not in weights:
                configured = await repository.role_multipliers(scope.scope_id or 0)
                weights[scope] = tuple(RoleMultiplier(scope, role_id, value) for role_id, value in configured.items())
            return weights[scope]

        return RoleWeightPolicy(multipliers)

    async def relevant_emojis(self, guild_id: int) -> frozenset[str]:
        """Return the emojis that vote on any enabled board reading from this guild."""
        # Every process observes committed alias changes, including edits whose UI refresh failed.
        async with self._uow_factory() as uow:
            return await uow.starboards.relevant_emojis(guild_id)

    async def record_vote(self, origin: OriginMessage, emoji: str, *, channels: Collection[int]) -> StarboardVoteResult:
        """Record accepted votes across matching boards in one transaction.

        `channels` are the ones a board may read the message through: its own and, in a
        thread, the parent channel.

        A member has one vote per origin and board, so another emoji replaces it.
        Removal is requested if any rejecting board asks for cleanup, even when
        another board accepts the same reaction.
        """
        actor = self._actor.require_user()
        user_id = actor.require_discord_user_id()
        if actor.guild_id != origin.guild_id:
            raise AuthorizationError
        async with self._uow_factory() as uow:
            weight_policy = self._weight_policy(uow.starboards)
            pending: list[PendingVote] = []
            remove_reaction = False
            for config in await uow.starboards.configs_for_source(origin.guild_id, channels):
                verdict = evaluate_vote(config, origin, actor, emoji)
                if verdict.action == "remove_reaction":
                    remove_reaction = remove_reaction or config.remove_invalid_reactions
                    continue
                if verdict.action != "accept" or verdict.direction is None:
                    continue
                scope = WeightScope(config.guild_id, "starboard", config.id)
                role_weight = await weight_policy.calculate(actor, scope)
                option = next(item for item in config.emojis if item.emoji == emoji)
                assert role_weight is not None
                pending.append(PendingVote(config, emoji, verdict.direction, role_weight * option.multiplier))
            keys = await uow.starboards.record_votes(origin, user_id, pending) if pending else ()
            result = StarboardVoteResult(tuple(keys), remove_reaction)
            await uow.commit()
            return result

    async def withdraw_vote(self, origin_message_id: int, emoji: str) -> tuple[EntryKey, ...]:
        user_id = self._actor.require_discord_user_id()
        async with self._uow_factory() as uow:
            result = tuple(await uow.starboards.withdraw_vote(origin_message_id, user_id, emoji))
            await uow.commit()
            return result

    async def recount(
        self, origin: OriginMessage, reactions: tuple[tuple[UserActor, str], ...], *, channels: Collection[int]
    ) -> tuple[EntryKey, ...]:
        """Replace the origin's stored votes from a complete reaction snapshot.

        `channels` are those of `record_vote`.

        Later accepted reactions win when a member has several emojis on the same
        board. The repository removes old votes across all boards for this origin,
        including votes whose boards no longer accept the source.
        """
        requester = self._actor
        if not isinstance(requester, UserActor) or requester.guild_id != origin.guild_id:
            raise AuthorizationError
        async with self._uow_factory() as uow:
            await self._permissions.require(requester, STARBOARD_BOARD_RECOUNT, uow=uow)
            weight_policy = self._weight_policy(uow.starboards)
            configs = await uow.starboards.configs_for_source(origin.guild_id, channels)
            accepted: dict[tuple[int, int], tuple[int, PendingVote]] = {}
            for actor, emoji in reactions:
                user_id = actor.require_discord_user_id()
                for config in configs:
                    verdict = evaluate_vote(config, origin, actor, emoji)
                    if verdict.action != "accept" or verdict.direction is None:
                        continue
                    scope = WeightScope(config.guild_id, "starboard", config.id)
                    role_weight = await weight_policy.calculate(actor, scope)
                    option = next(item for item in config.emojis if item.emoji == emoji)
                    assert role_weight is not None
                    accepted[(user_id, config.id)] = (
                        user_id,
                        PendingVote(config, emoji, verdict.direction, role_weight * option.multiplier),
                    )
            result = tuple(await uow.starboards.recount_votes(origin, tuple(accepted.values())))
            await uow.commit()
            return result

    async def clear_votes(self, origin_message_id: int, emoji: str | None = None) -> tuple[EntryKey, ...]:
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = tuple(await uow.starboards.clear_votes(origin_message_id, emoji))
            await uow.commit()
            return result

    async def entries_linking_edits(self, origin_message_id: int) -> tuple[EntryKey, ...]:
        """Return the entries to render again after their source message was edited."""
        async with self._uow_factory() as uow:
            return tuple(await uow.starboards.entries_linking_edits(origin_message_id))

    async def mark_origin_deleted(self, origin_message_id: int) -> tuple[EntryKey, ...]:
        return await self.mark_origins_deleted((origin_message_id,))

    async def mark_origins_deleted(self, origin_message_ids: Collection[int]) -> tuple[EntryKey, ...]:
        """Refresh purged origins, bounding the locks held by one transaction."""
        self._actor.require_worker()
        result: list[EntryKey] = []
        for batch in batched(origin_message_ids, 100, strict=False):
            async with self._uow_factory() as uow:
                result.extend(await uow.starboards.mark_origins_deleted(batch))
                await uow.commit()
        return tuple(result)

    async def snapshots(self, guild_id: int) -> tuple[StarboardSnapshot, ...]:
        """Return the guild's boards with their role weights, for an editor to show and save against."""
        async with self._uow_factory() as uow:
            return tuple(await uow.starboards.snapshots(guild_id))

    async def reserve_id(self) -> int:
        """Allocate an unused identity before issuing a creation command."""
        async with self._uow_factory() as uow:
            return await uow.starboards.reserve_id()

    async def list_for_guild(self, guild_id: int) -> tuple[StarboardConfig, ...]:
        async with self._uow_factory() as uow:
            return tuple(await uow.starboards.list_for_guild(guild_id))

    async def get(self, guild_id: int, name: str) -> StarboardConfig | None:
        async with self._uow_factory() as uow:
            return await uow.starboards.get_by_name(guild_id, name)

    async def entry_state(self, starboard_id: int, origin_message_id: int) -> EntryState | None:
        """Return one entry's config, origin and score, for rendering."""
        async with self._uow_factory() as uow:
            return await uow.starboards.entry_state(starboard_id, origin_message_id)

    async def top_posts(
        self, starboard_id: int, *, since: Instant | None = None, selector: PageSelector, page_size: int
    ) -> Page[StarredPost]:
        """Page through what a board shows, highest score first.

        `since` leaves out messages written before it. Callers check that the reader can open
        the board's channel.
        """
        async with self._uow_factory() as uow:
            return await uow.starboards.top_posts(starboard_id, since=since, selector=selector, page_size=page_size)

    async def random_post(self, starboard_id: int, *, since: Instant | None = None) -> StarredPost | None:
        """Pick one of the messages `top_posts` would list."""
        async with self._uow_factory() as uow:
            return await uow.starboards.random_post(starboard_id, since=since)

    async def referenced_channels(self, guild_id: int) -> frozenset[int]:
        """Return the guild's channels that enabled boards post to or read from.

        Sources that cover every channel in the guild are not listed. Disabled boards are left
        out because nothing posts to them, so a deleted destination is not checked again after
        `forget_channels` has disabled its board.
        """
        async with self._uow_factory() as uow:
            return await uow.starboards.referenced_channels(guild_id)

    async def forget_channels(self, guild_id: int, channel_ids: Collection[int]) -> None:
        """Stop using channels of this guild that Discord has deleted.

        A board whose destination is gone is disabled rather than deleted, so an administrator
        can point it at a new channel and keep its configuration. A source channel that is gone
        is removed from every board that read from it.
        """
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.starboards.forget_channels(guild_id, channel_ids)
            await uow.commit()
