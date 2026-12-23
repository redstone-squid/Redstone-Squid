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
- **Late acknowledgements.** A guild `/help` request expired with Discord code
  `10062` (`93240ad042f4`). [Command dispatch](../squid/bot/errors.py) now
  waits at most a second for the guild locale, and commands that declare `defer`
  acknowledge before the caller's account is looked up. Commands that choose
  their audience in the handler, such as [help](../squid/bot/help_cog.py) and
  `/search`, still wait for [that lookup](../squid/bot/actors.py) when the account
  cache is cold.

## Autocomplete

- **Slow lookups.** [The 1.2-second deadline](../squid/bot/utils/autocomplete.py)
  cancels the lookup even during a database query. Report `eda0731f0cb6`
  captured cancellation in SQLAlchemy’s connection pool while completing a
  build version. Six interactions expired around the same time (including
  `ccb6196da0af`, `b4f0c1c3305f` and `88bdb1d37d3a`).
  Measure connection invalidations under load. Consider a
  shorter database statement timeout or an independently supervised lookup
  that can finish after the dropdown returns empty.
