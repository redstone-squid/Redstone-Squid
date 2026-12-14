# Open issues from the August 2026 reports

The references below identify the original incidents. For the full notes,
run `git show ac4e5e2ad:docs/bugs.md`. See [stored error reports](error-reports.md)
to investigate a new occurrence.

## Discord messages

- **Build-log ingestion.** [Inference](../squid/core/builds/application/inference.py)
  now keeps malformed or mixed-edition version claims for review. That covers
  `a3f96a34997f` and the seven later malformed specs. Other failures can still
  leave the author without a card. [Inference runs](../squid/core/submissions/application/inference_runs.py)
  record a failed attempt and re-raise. [Message intake](../squid/bot/submission/message_intake.py)
  handles only draft capacity errors before refreshing posts. Give authors a
  way to recover a failed run using its original message IDs.
- **Version announcements.** [VersionTracker](../squid/bot/version_tracking_cog.py)
  now ignores non-version posts (`fac83e0a8fe3`, `6e8919db2951`). After
  saving a valid version it looks up the channel in the bot cache, which
  can return `None`. Reply through
  `message.channel` so a cache miss cannot hide a successful write.
- **Late acknowledgements.** A guild `/help` request expired with Discord code
  `10062` (`93240ad042f4`). [Command dispatch](../squid/bot/errors.py) still
  awaits [locale resolution](../squid/bot/i18n.py) before the handler runs.
  Check the first response with a cold guild locale cache and a slow database.
  [Help](../squid/bot/help_cog.py) explicitly defers only for user installs.
  Check whether sending an error notice after expiry still creates a second report.

## Autocomplete

- **Search scope.** Select `scope: restrictions` and type `width` in the
  query field. [Discord](../squid/bot/catalogue/search/contextual.py) uses
  the presence of a scope to bypass a contextual picker, then passes no
  scope to [the query provider](../squid/core/suggestions/infrastructure/providers/search_query.py).
  Pass the [mapped search scope](../squid/bot/catalogue/search/entry.py)
  in the suggestion context. Patterns and restrictions both use `metadata`.
- **Slow lookups.** [The 1.2-second deadline](../squid/bot/utils/autocomplete.py)
  cancels the lookup even during a database query. Report `eda0731f0cb6`
  captured cancellation in SQLAlchemy’s connection pool while completing a
  build version. Six interactions expired around the same time (including
  `ccb6196da0af`, `b4f0c1c3305f` and `88bdb1d37d3a`).
  Measure connection invalidations under load. Consider a
  shorter database statement timeout or an independently supervised lookup
  that can finish after the dropdown returns empty.

## DNS outages

- [Log capture](../squid/core/diagnostics/log_capture.py) recorded 47 gateway
  reconnect errors on August 19 (`fc256f2fa85b`, `4ee47ebb17d8`, `ff0faad1da07`).
  Group repeated `discord.client` reconnects while keeping terminal failures
  visible. A [reconciliation job](../squid/core/sync/application.py) exhausted
  its retries during the outage (`3ad3d5bd7b99`). Check the retry window
  against the outage duration before changing the eight-attempt default.
- A database connection failed during `schematic-jobs` with `socket.gaierror`
  (`1da5b8e2f1a8`). [The supervisor](../squid/runtime.py) reports the failed
  run and waits for the next wake-up. If this delays recovery, retry transient
  connection acquisition failures with bounded backoff before starting work.
