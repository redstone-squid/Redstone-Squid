# Create a database migration

Set `SQUID_DATABASE_URL` to a development database with PostgreSQL 15+ and
pgvector. Run `just db-upgrade` before editing the models.

1. Edit the model in `squid/core/<context>/models.py` or its `models/` package.
   Register new modules in [model_registry.py](../squid/core/persistence/model_registry.py).
   Alembic can propose dropping an existing table if its model is missing from metadata.
2. Run `just db-revision "describe the change"` and read the generated upgrade
   and downgrade. Write backfills and procedure changes explicitly.
3. Run `just db-upgrade` and `just db-check`. With Docker available, run
   `just test tests/integration/test_alembic_migrations.py` to check a fresh database.
4. Regenerate the [schema views](../schema/README.md) with `just schema-docs`
   and commit them with the migration.

## Functions and triggers

Edit one definition per SQL file in [postgres_entities](../squid/core/persistence/postgres_entities/).
Use `functions/` or `triggers/`. The SQL determines the entity's identity.
Inspect the generated SQL because `alembic-utils` only partially parses each file.
Leave `pre_schema_audit_entities/` alone. Older revisions depend on those definitions.

## An applied revision changed

Alembic records the migration step, build, duration and script digest in
`alembic_migration_history` in the same transaction. An upgrade checks the
recorded digests for ancestors of the current heads. A clean install cannot
detect that an older installation ran a different copy of the file.

If a digest differs, restore the original script and put the change in a new
revision. Only after confirming the change was cosmetic can you accept new
digests with [repair_script_digests](../squid/core/persistence/migration_history.py)
inside a database transaction. This appends a stamp and preserves the original
history. A missing digest leaves that revision unverified.

## Adopting the existing Supabase database

The baseline matches Supabase through migration `20260330091500`. The next
Alembic revision includes `20260728090000_vote_session_options.sql`.

**Stamping skips schema changes.** Verify a backup and confirm that the target
matches the baseline before running these commands.

```sh
uv run --locked alembic stamp 20260728_baseline
uv run --locked alembic upgrade head
uv run --locked alembic check
```

After cutover, manage revisions with Alembic. Stop using `supabase db push`.
