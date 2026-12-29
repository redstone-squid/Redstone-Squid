"""Discord's interaction deadlines, and the watchdog that answers before the first one."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime

import anyio
from anyio.abc import TaskGroup

import discord
from squid_ui.runtime.tasks import unwrap_single_error

RESPONSE_WINDOW = 3.0
"""Seconds Discord waits for the first response to an interaction."""
EDIT_WINDOW = 900.0
"""Seconds an interaction can edit its messages."""
DEFAULT_DISCORD_LATENCY = 1.5


def check_latency(latency: float) -> None:
    """Reject an allowance that leaves no time to respond."""
    if not 0 < latency < RESPONSE_WINDOW:
        message = "discord_latency must be greater than zero and below Discord's 3-second response limit"
        raise ValueError(message)


def interaction_age(interaction: discord.Interaction | None) -> float:
    """Seconds since Discord created the interaction."""
    created = getattr(interaction, "created_at", None)
    return max(0.0, (discord.utils.utcnow() - created).total_seconds()) if isinstance(created, datetime) else 0.0


def seconds_to_respond(interaction: discord.Interaction | None, latency: float) -> float:
    """Seconds left to start a first response that takes `latency` to reach Discord."""
    return max(0.0, RESPONSE_WINDOW - latency - interaction_age(interaction))


async def defer_once(interaction: discord.Interaction, *, ephemeral: bool | None = None) -> bool:
    """Defer an update, or a new message when its visibility is supplied."""
    if interaction.response.is_done():
        return False
    # The watchdog can fire while a render or handler is awaiting Discord.
    lock = interaction.extras.setdefault("squid_ui.defer_lock", asyncio.Lock())
    async with lock:
        if interaction.response.is_done():
            return False
        try:
            if ephemeral is None:
                await interaction.response.defer()
            else:
                await interaction.response.defer(ephemeral=ephemeral, thinking=True)
        except discord.InteractionResponded:
            return False
        except discord.HTTPException as error:
            # A direct response may reach Discord before discord.py records it.
            if error.code != 40060:
                raise
            return False
        return True


def would_wait(lock: asyncio.Lock) -> bool:
    """Whether acquiring `lock` now would wait, so a press should be acknowledged first.

    `locked()` alone misses the moment after a release, before the woken waiter takes the
    lock: asyncio's lock is fair and queues a new caller behind that waiter.
    """
    return lock.locked() or bool(lock._waiters)  # pyright: ignore[reportPrivateUsage]


@asynccontextmanager
async def watch_acknowledgement(
    interaction: discord.Interaction | None,
    *,
    latency: float = DEFAULT_DISCORD_LATENCY,
    on_timeout: Callable[[], Awaitable[None]] | None = None,
    on_return: Callable[[], Awaitable[None]] | None = None,
) -> AsyncGenerator[TaskGroup]:
    """Protect the dispatch from gateway arrival through its last delivery.

    A route that owns the response audience can supply its own deferral.
    A modal trigger can reserve the slot until its handler returns.
    """
    deadline = anyio.current_time() + seconds_to_respond(interaction, latency)

    async def watchdog() -> None:
        if deadline > anyio.current_time():
            await anyio.sleep_until(deadline)
        if interaction is not None and not interaction.response.is_done():
            if on_timeout is None:
                await defer_once(interaction)
            else:
                await on_timeout()

    with unwrap_single_error():
        async with anyio.create_task_group() as tasks:
            if interaction is not None and not interaction.response.is_done():
                if deadline <= anyio.current_time():
                    await watchdog()
                else:
                    tasks.start_soon(watchdog)
            yield tasks
            if interaction is not None and not interaction.response.is_done():
                if on_return is None:
                    await defer_once(interaction)
                else:
                    await on_return()
            tasks.cancel_scope.cancel()
