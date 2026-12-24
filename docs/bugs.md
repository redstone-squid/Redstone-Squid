# Open issues from the August 2026 reports

The references below identify the original incidents. For the full notes,
run `git show ac4e5e2ad:docs/bugs.md`. See [stored error reports](error-reports.md)
to investigate a new occurrence.

## Discord messages

- **Build-log ingestion.** When [inference](../squid/core/builds/application/inference.py)
  fails, the author can retry from their drafts or by using **Scan Build Message**
  on the post, but nothing tells them it failed. A failure before
  [the run is saved](../squid/core/submissions/application/inference_runs.py),
  including a full intake queue, leaves nothing to retry.
- **Late acknowledgements.** A guild `/help` request expired with Discord code
  `10062` (`93240ad042f4`). [Command dispatch](../squid/bot/errors.py) now
  waits at most a second for the guild locale, and commands that declare `defer`
  acknowledge before the caller's account is looked up. `/search` and `/builds`
  have a `private` option, so they acknowledge in [the handler](../squid/bot/submission/cog.py)
  and still wait for [that lookup](../squid/bot/actors.py) when the account cache
  is cold.

## Autocomplete

- **Tag search fields.** Select `scope: restrictions` and type `width` in the
  query field. The dropdown offers build fields because the `metadata` scope
  [accepts every field](../squid/core/search/application/fields.py). Decide
  which fields tags have and narrow the registry for that scope too.
- **Slow lookups.** [The 1.2-second deadline](../squid/bot/utils/autocomplete.py)
  cancels the lookup even during a database query. Report `eda0731f0cb6`
  captured cancellation in SQLAlchemy’s connection pool while completing a
  build version. Six interactions expired around the same time (including
  `ccb6196da0af`, `b4f0c1c3305f` and `88bdb1d37d3a`).
  Measure connection invalidations under load. Consider a
  shorter database statement timeout or an independently supervised lookup
  that can finish after the dropdown returns empty.
