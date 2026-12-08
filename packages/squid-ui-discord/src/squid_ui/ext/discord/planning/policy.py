"""Discord-specific realization policy, layered over shared offer constraints."""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import override

from squid_ui.planning.offers.policy import OfferPolicy, OfferScope


@dataclass(frozen=True, slots=True)
class DiscordOfferPolicy(OfferPolicy):
    """Shared constraints plus what Discord's native vocabulary needs.

    Attributes:
        native_controls: Whether controls may use Discord's native selects and entity pickers.
        native_v2: Whether Components V2 native nodes are available.
        embed_limits: Classic embed limits by field, for native embeds.
    """

    native_controls: bool = False
    native_v2: bool = False
    embed_limits: Mapping[str, int] | None = None


@dataclass(frozen=True)
class DiscordOfferScope[R](OfferScope[R]):
    policy: DiscordOfferPolicy
    native_text_capacity: int | None = None

    @property
    @override
    def text_capacity(self) -> int | None:
        return self.native_text_capacity if self.native_text_capacity is not None else super().text_capacity

    @classmethod
    def from_scope(cls, scope: OfferScope[R]) -> DiscordOfferScope[R]:
        """Keep shared constraints while supplying native defaults on other targets."""
        policy = scope.policy
        if not isinstance(policy, DiscordOfferPolicy):
            policy = DiscordOfferPolicy(**{item.name: getattr(policy, item.name) for item in fields(OfferPolicy)})
        return cls(scope.occurrence, scope.context, policy)
