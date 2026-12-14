# Testing

Run these from the repository root.

| Task | Command |
| --- | --- |
| One package | `just test packages/squid-reactivity` |
| One behavior | `just test tests/unit/bot -k build_editor` |
| Offline Discord commands | `just test tests/e2e/discord` |
| Default offline suite in parallel | `just test` |
| PostgreSQL integration and storage contracts | `just test-integration` |
| Parser properties or draft edits | `just fuzz-parsers` or `just fuzz-api` |
| All Python suites, including deployment checks | `just test-all` |

The default selection in [pyproject.toml](../pyproject.toml) covers unit, architecture,
Discord and workspace package tests. Passing arguments forwards them to pytest
without starting parallel workers. PostgreSQL, draft fuzzing and some deployment
tests need Docker. Use `--storage-postgres` when targeting the storage package's
PostgreSQL contracts directly.

## Pick the cheapest test that can see the behavior

- **Domain** — exercise a rule directly with values. Hypothesis can shrink a
  parser failure to the smallest input that triggers it.
- **Application** — use a small stateful fake when the result depends on earlier
  calls. Mock a narrow boundary when the interaction itself matters.
- **PostgreSQL** — check custom queries, constraints, locks and transactions
  against a [fresh clone of the migrated database](integration/conftest.py).
  Skip inherited CRUD behavior unless Squid changes it.
- **Discord** — use `stage()` for [screen interactions](../docs/bot-screens.md).
  Use SimCord to invoke a command as a guild member and inspect the outgoing
  Discord requests, including allowed mentions.

Keep data builders beside their first caller. Move them to [support](support/)
when several modules need them. Use fixtures for resources that need setup or
cleanup. Explain skips and keep live third-party services opt-in.
