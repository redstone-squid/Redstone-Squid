# Contributing

For substantial bot changes, contact `papetoast` on Discord. For larger Squid UI
changes, open an issue to discuss the design. Please follow the
[code of conduct](CODE_OF_CONDUCT.md).

## Start locally

Install [uv](https://docs.astral.sh/uv/) and [just](https://github.com/casey/just).
Run `just init` to sync the locked Python 3.15 environment and install Git hooks.
The workspace packages also support Python 3.14.

| Command | Open | Extra tools |
| --- | --- | --- |
| `just dev-bot` | [Discord build editor](http://127.0.0.1:8003) | None |
| `just dev-web` | [Fixture catalogue](http://127.0.0.1:4322/builds) or [component stories](http://127.0.0.1:4322/design-system) | Bun and Node 24 |
| `just dev-api` | [Two searchable doors](http://127.0.0.1:8000/v1/builds) | Docker |
| `just dev` | Catalogue connected to the sample Python API, plus the independent Discord preview | Bun, Node 24 and Docker |

These commands need no secrets. The API migrates a temporary PostgreSQL database
on startup. Wait for [readiness](http://127.0.0.1:8000/readyz) before opening the
catalogue. Ctrl-C stops the processes and discards the sample database.
Use `just run` only with a [configured bot, API and worker](../docs/public/docker.md).
For processes outside Compose, use `localhost` for the database host.

## Make a change

- [Discord commands and screens](../docs/bot-screens.md)
- [Build attributes](../docs/new-build-attribute.md), [edits](../docs/edits.md) and [migrations](../docs/new-migration.md)
- [Record criteria](../docs/record-computation.md#add-a-criterion)
- [API responses and catalogue pages](../docs/new-build-attribute.md#expose-a-field-in-the-catalogue)
- [Translations](../docs/i18n.md) and [failed background jobs](../docs/error-reports.md#debug-a-failed-background-job)

For API or translation changes, run `just init-web` once, then `just generate-api`
or `just generate-i18n`. Use `just generate` for both. `just check-contracts`
checks the generated files without editing them.

## Check the result

Run `just test tests/unit/bot -k build_editor` for a focused example.
[Testing](../tests/README.md) lists the offline and Docker suites.
`just check` selects checks from staged, unstaged and untracked changes. Use
`just check --list` to see the commands or `just check origin/master` to include
commits. This selection follows directories and can miss callers in other packages.

`just lint` reports Python issues. `just fix` edits files. `just typecheck` runs Pyrefly.
`just check-all` runs the full local Python and web checks, including Docker and
bundle budgets. CI also runs BasedPyright and browser checks.

For a cleanup, `just health` lists frequently edited Python files with complex
functions, identical bodies and possible unused code. Pass a revision to compare
type ignores. `just profile tests/unit/records` adds a local sample of slow tests
and the lines only they covered. Different assertions can cover the same lines.

## Framework changes

Keep the [package boundaries](../tests/architecture/test_boundaries.py) intact.
Update public exports, their snapshots and the relevant guide together.
The [distributions](../scripts/squid_ui_release.py) share one version.
Run `just test packages tests/architecture` before a framework release.

Keep commits small. Use an imperative subject such as `builds: parse tick units
in time strings`. Explain non-obvious tradeoffs in the body. A maintainer signs
off before merge.
