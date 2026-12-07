# BUGS

The `admin records-lookup` unmatched-category report (`b03322f1d85e`) was fixed as part of the
systemic structured-error migration in `docs/plans/completed/structured-errors.md`; the application/domain
architecture rule now rejects new bare builtin raises.

## `on_message` build inference has no error boundary

`BuildCommands.infer_build_from_message` (`squid/bot/submission/cog.py`) is a raw
`on_message` listener that calls `ingest_message_bundle` → `BuildInferenceService.infer` →
`VersionService.resolve_spec` with nothing catching exceptions along the way. When the AI-inferred
`version_spec` names both editions, `VersionService._edition_from_spec`
(`squid/core/versions/application/services.py:66-73`) raises `InvalidVersionError`, which propagates
straight out of the listener; discord.py's default handling just logs "Ignoring exception in
on_message" and drops it. The user who posted the build gets no card, no error message, and no
indication anything went wrong — the message is silently never turned into a submission. Caught in
production on 2026-08-17 11:34:53 UTC (reference `a3f96a34997f`) via a message in a build-log
channel using mixed Java/Bedrock language. The same gap swallows any other exception from inference or
version resolution, not just this one; `infer_build_from_message` needs the same kind of error
boundary the app-command surfaces already have.

Seven further reports on August 18–19 came from malformed numeric specs. The parser now raises
`InvalidVersionError` for those inputs. The listener still needs to handle that error.

## `on_message_version_add` has no error boundary either

`VersionTracker.on_message_version_add` (`squid/bot/version_tracking_cog.py:54-69`) is the second raw
`on_message` listener with nothing catching exceptions. Every message posted in the version-tracker
channel has its first line fed straight to `VersionService.add`, which calls `parse_version_string`
and raises `InvalidVersionError` for anything that is not a version — so ordinary chatter in that
channel raises out of the listener and discord.py logs "Ignoring exception in on_message". Caught
in production on 2026-08-17 17:48:21 UTC (reference `fac83e0a8fe3`) and again on 2026-08-18 16:53:43 UTC
(reference `6e8919db2951`). Unlike the build-inference
case nothing is silently lost, but the poster gets no feedback that their line was rejected, and
every non-version message files an error report, so the channel's normal traffic is indistinguishable
from real failures in the store.

Line 66 is a second, latent fault on the same path: `self.bot.get_channel(channel_id).send(...)` is
`# type: ignore`d over a `Channel | None`, so an uncached channel turns the success path into an
`AttributeError` with the version already written to the database.

## Autocomplete's response deadline cancels inside SQLAlchemy's greenlet bridge

`suggests` (`squid/bot/utils/autocomplete.py:80`) bounds a suggestion lookup with
`anyio.move_on_after(RESPONSE_BUDGET_SECONDS)` so a slow source degrades to an empty dropdown. The
budget works, but the cancellation lands inside an in-flight SQLAlchemy query: on 2026-08-18
05:58:55 UTC a `build submit` autocomplete was cut off in `VersionRepository.list`
(`squid/core/versions/infrastructure/repository.py:42`) and the `CancelledError` — "Cancelled via cancel
scope 74eb80be8730; reason: deadline exceeded" — propagated out through `greenlet_spawn` into
`AsyncAdaptedQueuePool`, which logged it (reference `eda0731f0cb6`). The `except Exception` at line
82 cannot see it, by design; the pool is where it surfaces.

Cancelling mid-query through the greenlet bridge is the hazard CLAUDE.md's concurrency rules exist
to avoid: the connection's state at the point of the throw is not well defined, so the pool
discards it. That means the failure mode is self-reinforcing — the slower the database, the more
autocompletes hit the deadline, and each one costs a pooled connection. Six `10062 Unknown
interaction` reports for the same command and user in the surrounding 2.3 seconds (`ccb6196da0af`,
`b4f0c1c3305f`, `88bdb1d37d3a`, +3) are the same incident seen from Discord's side. The budget
wants to bound the *response*, not kill the query: run the lookup as an owned task and abandon its
result on deadline, or give the query its own statement timeout instead of cancelling it.

## `_ServerSettingModelRepository` assumes default `id` attribute, crashing all `ServerSetting` updates

`ServerSetting` (`squid/core/settings/infrastructure/models.py:18`) defines `server_id` as its primary key.
`_ServerSettingModelRepository` (`squid/core/settings/infrastructure/repository.py:13-15`) subclasses
`BaseAsyncRepository[ServerSetting]` (Advanced-Alchemy's `SQLAlchemyAsyncRepository`), which defaults
`id_attribute = "id"`. When `repository.update(row)` is called (`SettingsRepository.set`, `set_locale`,
or `on_guild_remove`), Advanced-Alchemy calls `self.get_id_attribute_value(data, id_attribute=id_attribute)`
and inspects `row.id`, raising `AttributeError: 'ServerSetting' object has no attribute 'id'`, which
Advanced-Alchemy wraps and re-raises as `advanced_alchemy.exceptions.RepositoryError: There was an error during data processing`.

Caught in production on 2026-08-19 04:30:30 UTC (reference `e6125caaa758`) when changing a setting channel
via `SettingChannelSelect` (`squid/bot/settings/screen.py:363`). Any update to existing server settings or
locale configuration fails. Fix by setting `id_attribute = "server_id"` on `_ServerSettingModelRepository`.

## `/search query:...` autocomplete only suggests build search syntax and is unaware of `scope`

The `/search` command (`squid/bot/submission/search.py:175-191`) accepts a `scope` option
(`SearchTarget`: `records`, `builds`, `patterns`, `restrictions`, `everything`) alongside `query`, `sort`,
and `mode`. Autocomplete for `query` is wired with `@autocompletes(sort="search_sorts", query="search_query")`.

`SearchQueryProvider` (`squid/core/suggestions/infrastructure/providers/search_query.py:42-105`) completes query
tokens against `DEFAULT_FIELD_REGISTRY` (`squid/core/search/application/fields.py:97-132`) and queries `build`
filter values. It receives no `scope` context from the Discord interaction options, nor does `SearchQueryProvider`
or `FieldRegistry` filter fields and value suggestions by `SearchScope`.

When a user selects `scope: restrictions` or `scope: patterns` (which query `SearchScope.METADATA`), or
`scope: records`, autocomplete still offers build-only fields (such as `width:`, `height:`, `volume:`,
`closing_time:`) and build filter values instead of metadata-specific fields (`kind:`, `category:`, etc.).
`suggests` in `squid/bot/utils/autocomplete.py` needs to extract `scope` from the interaction options, and
`SearchQueryProvider` / `FieldRegistry` need to scope available fields and filter values to the target `SearchScope`.

## Transient gateway DNS reconnect errors flood `error_reports` and dead-letter sync jobs

During network or DNS hiccups, `discord.client` logs gateway reconnection attempts with attached
`aiohttp.client_exceptions.ClientConnectorDNSError` exceptions at `ERROR` level ("Attempting a reconnect in Xs").
Because `ErrorReportLogHandler` captures every logged exception at ERROR level (`surface = log`), normal
reconnection backoff floods the `error_reports` table — 47 reports filed between 2026-08-19 06:03 and 11:13 UTC
(references `fc256f2fa85b`, `4ee47ebb17d8`, ..., `ff0faad1da07`).

During the same incident, `squid.bot.sync.cog` (`squid/bot/sync/cog.py:54`) encountered a DNS timeout
connecting to `discord.com:443` and dead-lettered a post reconciliation job (reference `3ad3d5bd7b99` on 2026-08-19
09:59:35 UTC, `work_lost = true`). Transient gateway reconnect chatter should be ignored by the log-capture handler,
and reconciler jobs need backoff/retry tolerance for transient network outages before dead-lettering.

## Background worker pool checkout fails on transient DNS glitch without retry

On 2026-08-18 13:09:00 UTC, the `schematic-jobs` background job worker crashed during database pool checkout
when `asyncpg.connect` raised `socket.gaierror: [Errno -3] Temporary failure in name resolution`
(reference `1da5b8e2f1a8`, `surface = background_job`). The background supervisor logged and captured the failure
immediately rather than retrying connection acquisition with exponential backoff on transient socket/DNS errors.

## `/help` command does not defer, causing `10062 Unknown interaction` and cascade in error responder

`HelpCog.help` (`squid/bot/help_cog.py:77-125`) performs async work (resolving guild locale overrides via
`resolve_locale` and inspecting command trees) before calling `interaction.response.send_message`, without
first calling `interaction.response.defer()`. If database queries or event loop latency push the response past
Discord's 3-second interaction token deadline, `send_message` fails with `NotFound: 404 Not Found (error code: 10062): Unknown interaction`
(reference `93240ad042f4` on 2026-08-19 12:56:08 UTC).

The failure then cascades: `squid.bot.errors._handle_discord_error` catches the exception and attempts to send
an error card via `interaction.response.send_message` (`squid/bot/errors.py:318,369`), which immediately throws
a second `10062 Unknown interaction` because the interaction is already dead, filing a second error report. `/help`
should defer immediately, and the error handler should recognize expired interaction tokens instead of attempting
an invalid response.
