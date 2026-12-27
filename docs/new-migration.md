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

## Databases older than the baseline

The [baseline](../squid/core/persistence/migrations/versions/2026_12_27_1800-f3b8d61c7e29_baseline.py)
replaced every revision up to `f3b8d61c7e29` and kept that ID. Alembic cannot
locate the revision of an older database or restored backup. Upgrade it with the
last commit that has the full chain, then return to the current code:

```sh
git switch --detach 585a05c94
uv run --locked alembic upgrade head
```
