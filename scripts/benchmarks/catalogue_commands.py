"""Measure Discord catalogue commands with a read-only database and in-memory delivery."""

import argparse
import asyncio
import gc
from collections import defaultdict
from contextlib import AsyncExitStack
from statistics import median
from time import perf_counter
from typing import Any, cast

import discord
from sqlalchemy import event

from squid.bootstrap import create_bot_applications
from squid.bot.app import RedstoneSquid
from squid.bot.submission.cog import BuildCommands
from squid.config import load_bot_process_config
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.persistence.engine import DatabaseEngine
from squid_ui.ext.discord.testing import AsyncCallRecorder, InteractionHarness


async def run(pairs: int, host: str | None, port: int | None) -> None:
    config = load_bot_process_config().runtime
    samples: dict[tuple[str, str], list[tuple[float, float, float, float, float]]] = defaultdict(list)
    for iteration in range(pairs + 1):
        for command in ("records", "search") if iteration % 2 == 0 else ("search", "records"):
            async with AsyncExitStack() as stack:
                database = DatabaseEngine(config.database)
                stack.push_async_callback(database.close)
                engine = database.async_engine.sync_engine

                @event.listens_for(engine, "do_connect")
                def configure_connection(dialect, record, args, kwargs):
                    if host is not None:
                        kwargs["host"] = host
                    if port is not None:
                        kwargs["port"] = port
                    kwargs.setdefault("server_settings", {}).update(
                        default_transaction_read_only="on", statement_timeout="10000"
                    )

                sql: list[float] = []

                @event.listens_for(engine, "before_cursor_execute")
                def before_execute(conn, cursor, statement, params, context, many):
                    context.benchmark_start = perf_counter()

                @event.listens_for(engine, "after_cursor_execute")
                def after_execute(conn, cursor, statement, params, context, many, times=sql):
                    times.append((perf_counter() - context.benchmark_start) * 1000)

                bot = RedstoneSquid(create_bot_applications(database, config, stack))
                bot.owner_id = 2  # Resolve the synthetic user's owner check locally.
                cog = BuildCommands(bot)
                stack.push_async_callback(bot.close)
                await stack.enter_async_context(bot.ui.running())
                for message_id, cache in enumerate(("cold", "warm"), start=101):
                    sql.clear()
                    result = await invoke(bot, cog, command, message_id, sql)
                    if iteration:
                        samples[command, cache].append(result)

    print("command,cache,ack_ms,picker_ms,sql_ms,longest_sql_ms,gc_ms")
    for (command, cache), values in sorted(samples.items()):
        print(command, cache, *(f"{median(col):.1f}" for col in zip(*values, strict=True)), sep=",")


async def invoke(
    bot: RedstoneSquid, cog: BuildCommands, command: str, message_id: int, sql: list[float]
) -> tuple[float, float, float, float, float]:
    interaction = InteractionHarness(client=bot, message_id=message_id)
    ack: float | None = None
    gc_ms = 0.0
    gc_start = 0.0

    def collection(phase, info):
        nonlocal gc_ms, gc_start
        if phase == "start":
            gc_start = perf_counter()
        else:
            gc_ms += (perf_counter() - gc_start) * 1000

    ready: tuple[float, float, float, float] | None = None
    picker = "records.open" if command == "records" else "search.open"

    def observe(endpoint: AsyncCallRecorder) -> None:
        original = endpoint.callback

        async def record(*args, **kwargs):
            nonlocal ack, ready
            result = await original(*args, **kwargs) if original else endpoint.result
            elapsed = (perf_counter() - start) * 1000
            if ack is None:
                ack = elapsed
            view = kwargs.get("view")
            if (
                ready is None
                and view is not None
                and any(
                    isinstance(item, discord.ui.Select)
                    and item.custom_id
                    and item.custom_id.endswith(picker)
                    and item.options
                    and not item.disabled
                    for item in view.walk_children()
                )
            ):
                ready = elapsed, sum(sql), max(sql), gc_ms
            return result

        endpoint.callback = record

    for endpoint in (
        interaction.response.defer,
        interaction.response.send_message,
        interaction.edit_original_response,
        interaction.message_harness.edit,
        interaction.followup.edit_message,
    ):
        observe(endpoint)
    actor = UserActor(discord_user_id=interaction.user.id, guild_id=interaction.guild_id)
    gc.callbacks.append(collection)
    try:
        with current_acting_context.set(ActingContext.direct(actor)):
            start = perf_counter()
            # discord.py types callbacks as bound, but direct invocation needs the cog.
            if command == "records":
                await cast(Any, cog.records_workspace.callback)(cog, interaction.source)
            else:
                await cast(Any, cog.search_records.callback)(cog, interaction.source, query="5x5")
    finally:
        gc.callbacks.remove(collection)
    if ready is None or ack is None:
        message = f"/{command} did not deliver a populated {picker} picker"
        raise RuntimeError(message)
    return ack, *ready


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=8)
    parser.add_argument("--host", help="Override the database host, e.g. for a Docker port forward.")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    asyncio.run(run(args.pairs, args.host, args.port))
