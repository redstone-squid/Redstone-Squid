"""Built-in vote weighting policies."""

from collections.abc import Awaitable, Callable, Sequence
from typing import override

from squid.core.actors import UserActor
from squid.core.permissions.domain.catalogue import VOTE_LOG_DELETE_CAST
from squid.core.reactions.application import RoleWeightPolicy
from squid.core.reactions.domain import RoleMultiplier, WeightScope
from squid.core.voting.application.ports import VoteWeightPolicy
from squid.core.voting.domain import RoleWeight, VoteKind, VoteSessionSnapshot

type RoleWeightProvider = Callable[[int, VoteKind], Awaitable[Sequence[RoleWeight]]]


class RoleVoteWeightPolicy(VoteWeightPolicy):
    """Use the highest configured role multiplier, or 1 for a voter with none.

    Staff vote at the same weight as everyone else; they settle a review with a
    decision instead. Deletion votes also require the log-deletion voting capability.
    """

    def __init__(self, provider: RoleWeightProvider):
        async def multipliers(scope: WeightScope) -> tuple[RoleMultiplier, ...]:
            weights = await provider(scope.guild_id, VoteKind(scope.kind))
            return tuple(RoleMultiplier(scope, weight.role_id, weight.multiplier) for weight in weights)

        self._policy = RoleWeightPolicy(
            multipliers,
            eligibility=lambda actor, scope: (
                scope.kind != "delete_log" or VOTE_LOG_DELETE_CAST.name in actor.capabilities
            ),
        )

    @override
    async def calculate(self, actor: UserActor, session: VoteSessionSnapshot) -> float | None:
        if actor.guild_id is None:
            return None
        return await self._policy.calculate(actor, WeightScope(actor.guild_id, session.kind))
