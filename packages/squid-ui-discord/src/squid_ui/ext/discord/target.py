"""Discord targets bound to the shipped discord.py adapter, and the registry durable recovery resolves them from."""

from typing import cast

from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.adapter import DISCORD_ITEM, DISCORD_PY_27_ADAPTER, ItemFactory
from squid_ui.ext.discord.limits import CLASSIC_LIMITS, LIMITS, ClassicLimits, V2Limits
from squid_ui.ext.discord.planning.discord import (
    CLASSIC_PROTOCOL_CAPABILITIES,
    V2_PROTOCOL_CAPABILITIES,
    classic_target,
    components_v2_target,
)
from squid_ui.ext.discord.primitives.nodes import Extension, Node
from squid_ui.ext.discord.target_types import ClassicTarget, ComponentsV2Target, DiscordPy27Adapter, DiscordPyAdapter
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.target_types import Renderable

V2_CAPABILITIES = DISCORD_PY_27_ADAPTER.combine_capabilities(V2_PROTOCOL_CAPABILITIES)


CLASSIC_CAPABILITIES = CLASSIC_PROTOCOL_CAPABILITIES


def v2[ProfileT: DiscordPyAdapter = DiscordPy27Adapter](
    *, adapter: AdapterProfile[ProfileT] = DISCORD_PY_27_ADAPTER, limits: V2Limits = LIMITS
) -> Target[V2Limits, scene.ComponentsV2, ComponentsV2Target, ProfileT]:
    """A Components V2 target realized by discord.py."""
    return components_v2_target(adapter, limits=limits)


def classic[ProfileT: DiscordPyAdapter = DiscordPy27Adapter](
    *, adapter: AdapterProfile[ProfileT] = DISCORD_PY_27_ADAPTER, limits: ClassicLimits = CLASSIC_LIMITS
) -> Target[ClassicLimits, scene.ClassicMessage, ClassicTarget, ProfileT]:
    """A classic-message target realized by discord.py."""
    return classic_target(adapter, limits=limits)


def NativeItem[FallbackT](
    factory: ItemFactory, *, fallback: Renderable[FallbackT]
) -> Extension[ItemFactory, ComponentsV2Target | FallbackT]:
    """Create a measured Discord item with a required portable fallback."""
    return cast(
        Extension[ItemFactory, ComponentsV2Target | FallbackT],
        Extension(kind=DISCORD_ITEM, version=1, payload=factory, fallback=cast(Node, fallback)),
    )


DISCORD_V2_DPY27 = v2()
"""The default target: Components V2 over discord.py 2.7."""


DISCORD_V1_DPY27 = classic()
"""A classic Discord message over discord.py 2.7."""


class TargetRegistry:
    """Targets available for durable recovery, indexed by target triple.

    Built-in classic and Components V2 targets are registered by default. Registering
    replaces any target with the same triple; older snapshots still need to pass the
    version and fingerprint checks before they can use the replacement.

    Replacement lets an application register tighter limits for a built-in target,
    whose triple stays the same. Snapshots made with the old limits are then refused
    by the fingerprint check rather than silently planned against a different budget.
    """

    def __init__(self, *targets: Target, builtins: bool = True) -> None:
        self._targets: dict[str, Target] = {}
        for target in (DISCORD_V2_DPY27, DISCORD_V1_DPY27) if builtins else ():
            self.register(target)
        for target in targets:
            self.register(target)

    def register(self, target: Target) -> None:
        """Make `target` resolvable under its triple, replacing any already there."""
        self._targets[target.triple] = target

    def resolve(
        self,
        triple: str,
        version: int,
        fingerprint: str,
        adapter_capabilities: tuple[str, ...] | frozenset[str] | None = None,
    ) -> Target:
        """Resolve the recorded target and restrict it to its recorded adapter capabilities.

        Extra currently available capabilities are excluded before comparing fingerprints.

        Raises:
            LayoutInvariantError: The target is absent, required capabilities are missing,
                or the version or restricted fingerprint differs from the snapshot.
        """
        target = self._targets.get(triple)
        if target is None:
            known = ", ".join(sorted(self._targets)) or "none"
            message = f"no target registered for {triple!r} (registered: {known})"
            raise LayoutInvariantError(message)
        if target.version != version:
            message = f"target {triple!r} is version {target.version}; the snapshot was planned at {version}"
            raise LayoutInvariantError(message)
        recorded = target.adapter_capabilities if adapter_capabilities is None else frozenset(adapter_capabilities)
        missing = recorded - target.adapter_capabilities
        if missing:
            names = ", ".join(sorted(missing))
            message = f"target {triple!r} adapter no longer provides recorded capabilities: {names}"
            raise LayoutInvariantError(message)
        restricted = target.restrict_adapter_capabilities(recorded)
        if restricted.fingerprint != fingerprint:
            message = (
                f"target {triple!r} no longer matches the profile this snapshot was planned against; "
                "its capabilities or limits changed, so the stored render was fitted to different budgets"
            )
            raise LayoutInvariantError(message)
        return restricted

    def __contains__(self, triple: object) -> bool:
        return triple in self._targets


DEFAULT_TARGETS = TargetRegistry()
"""The built-in targets, resolvable without any registration."""
