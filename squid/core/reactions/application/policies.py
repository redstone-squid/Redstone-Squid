"""Reusable reaction weighting policies."""

from typing import override

from squid.core.actors import UserActor
from squid.core.reactions.application.ports import RoleMultiplierProvider, WeightPolicy
from squid.core.reactions.domain import WeightScope


class RoleWeightPolicy(WeightPolicy):
    """Use the highest configured multiplier for the actor's roles, or 1 when none of their roles has one."""

    def __init__(self, provider: RoleMultiplierProvider) -> None:
        self._provider = provider

    @override
    async def calculate(self, actor: UserActor, scope: WeightScope) -> float:
        multipliers = await self._provider(scope)
        configured = [item.multiplier for item in multipliers if item.role_id in actor.discord_role_ids]
        return max(configured, default=1.0)
