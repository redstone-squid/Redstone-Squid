"""Reusable reaction weighting policies."""

from collections.abc import Callable
from typing import override

from squid.core.actors import UserActor
from squid.core.reactions.application.ports import RoleMultiplierProvider, WeightPolicy
from squid.core.reactions.domain import WeightScope

type Eligibility = Callable[[UserActor, WeightScope], bool]


class RoleWeightPolicy(WeightPolicy):
    """Choose a reaction weight after the optional eligibility check.

    An ineligible actor receives None. Otherwise use the highest configured
    multiplier for their roles, or 1 when none of their roles has one.
    """

    def __init__(self, provider: RoleMultiplierProvider, *, eligibility: Eligibility | None = None) -> None:
        self._provider = provider
        self._eligibility = eligibility

    @override
    async def calculate(self, actor: UserActor, scope: WeightScope) -> float | None:
        if self._eligibility is not None and not self._eligibility(actor, scope):
            return None
        multipliers = await self._provider(scope)
        configured = [item.multiplier for item in multipliers if item.role_id in actor.discord_role_ids]
        return max(configured, default=1.0)
