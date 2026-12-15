"""Resolve the acting Discord account for user-initiated work."""

from collections.abc import Awaitable, Callable
from typing import Any

from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import Actor, UserActor
from squid_ui.ext.discord import ActionEvent, Request


async def with_account(event: ActionEvent, work: Callable[[ActionEvent, int], Awaitable[None]]) -> None:
    account_id = await ensure_account(event.context)
    await work(event, account_id)


async def ensure_account(
    request: Request[Any, Any], *, resolve_actor: Callable[[], Awaitable[Actor]] | None = None
) -> int:
    """Resolve the acting Discord user's account for a requested operation."""
    if resolve_actor is None:
        actor = UserActor(discord_user_id=request.user.id)
        application = request.client.current_application()
    else:
        actor = (await resolve_actor()).require_user()
        application = request.client.application_for(actor)
    account = await application.accounts.get_or_create_identity(
        IdentityProvider.DISCORD, str(actor.require_discord_user_id())
    )
    return account.id
