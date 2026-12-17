"""Endpoint declarations and delivery policy for Discord extensions."""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, cast

from squid.bot.actors import user_install_only
from squid.bot.ui import text_node
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.observability import TraceSurface, correlation_scope, trace_span
from squid_i18n import TextLike
from squid_ui import Conditional
from squid_ui.content.text import localization_scope
from squid_ui.ext.discord import Audience, Request, Response, ResponseSpec, Screen, ScreenNode
from squid_ui.ext.discord.acknowledgement import watch_acknowledgement
from squid_ui.routing import Endpoint, Proceed, RouteMatch, Router

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


ACKNOWLEDGEMENT_DELAY_SECONDS = 1.0

type AppRequest = Request[Any, RedstoneSquid]
type AppNode = ScreenNode[RedstoneSquid]
type AppContent = Sequence[Conditional[AppNode]]
"""Nodes for a render or tab body. `None` and `False` entries are skipped, so `cond and node` works."""


class ScreenUnavailable(Exception):
    """Send a localized explanation when a screen cannot open."""

    def __init__(self, message: TextLike) -> None:
        super().__init__()
        self.message = message


def response_policy(endpoint: Endpoint[AppRequest, ...]) -> ResponseSpec:
    if isinstance(endpoint.policy, ResponseSpec):
        return ResponseSpec(audience="personal").overlay(endpoint.policy)
    if endpoint.owner is not None and issubclass(endpoint.owner, Screen):
        return endpoint.owner.__response_spec__
    return ResponseSpec(audience="personal")


async def deliver(request: AppRequest, match: RouteMatch[AppRequest], proceed: Proceed) -> Any:
    """Apply the same tracing, acknowledgement, and delivery to every invocation."""
    policy = response_policy(match.endpoint)
    deferral = "public" if policy.audience == "public" else "private"

    async def acknowledge() -> None:
        await request.defer(deferral)

    attributes = {
        "squid.surface": TraceSurface.DISCORD_ROUTE,
        "squid.route.format": match.endpoint.path,
    }
    context = current_acting_context.get()
    if (
        context is None
        or not isinstance(context.operator, UserActor)
        or context.operator.discord_user_id != request.user.id
    ):
        actor = UserActor(
            discord_user_id=request.user.id,
            guild_id=request.guild.id if request.guild and not user_install_only(request.interaction) else None,
        )
        context = ActingContext.direct(actor)
    with (
        current_acting_context.set(context),
        localization_scope(request.localization),
        trace_span("ui.route", attributes),
        correlation_scope(),
    ):
        request.client.command_limits.check(request.user.id)
        async with watch_acknowledgement(
            request.interaction, timeout=ACKNOWLEDGEMENT_DELAY_SECONDS, on_timeout=acknowledge
        ):
            try:
                result: Any = await proceed()
            except ScreenUnavailable as error:
                result = Response[Any](text_node(error.message))
            if isinstance(result, Screen):
                return await request.respond(result)
            if isinstance(result, Response):
                audience = cast(Audience, request.audience or policy.audience)
                return await request.respond(result, audience=audience)
            return result


class AppRoutes(Router[AppRequest]):
    def __init__(self) -> None:
        super().__init__()
        self.add_middleware(deliver)
