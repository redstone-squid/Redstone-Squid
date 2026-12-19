# Database roles

Status: proposed, not started.

## Problem

The API, bot, worker and migrations all connect as `postgres`, a superuser that owns every table.
A SQL injection in the public API would therefore control the whole database, and a superuser can
run shell commands in the database container with `COPY ... TO PROGRAM`. Ownership also lets the
app disable the ledger's immutability triggers. Per-service limits such as a `statement_timeout`
for the API are impossible, and `pg_stat_statements`, which groups by role, cannot say which
service ran a query.

Nothing in the application needs superuser rights. Migrations need table ownership, because they
use `DISABLE TRIGGER` and DDL. Of the extensions, `vector` may need a superuser to create.
`btree_gist`, `fuzzystrmatch`, `pg_trgm` and `unaccent` are trusted, so the database owner can
create them.

## Design

| Role | Login | Owns or grants | Used by |
|---|---|---|---|
| `squid_owner` | no | Owns the schema, tables, sequences and functions | Migrations, through membership |
| `squid_migrate` | yes | Member of `squid_owner`; sets `role = squid_owner` | The `migrate` service |
| `squid_app` | no | DML on tables, sequences and functions; no DDL | Inherited by the three below |
| `squid_api`, `squid_bot`, `squid_worker` | yes | Member of `squid_app`, with per-role settings | One service each |

Separate login roles cost nothing once `squid_app` holds the grants. They are what make
`pg_stat_statements` and per-role settings work. Every service writes, so the first version
grants the same DML to all three. Narrowing each service to the tables it writes is a later step
that needs an audit of each service's writes.

`ALTER DEFAULT PRIVILEGES FOR ROLE squid_owner` grants `squid_app` access to objects that future
migrations create. `postgres` stays for operators and for creating extensions.

## Steps

1. A bootstrap SQL script, run by the existing `db-statements` service, creates the roles
   idempotently and creates `vector` as `postgres`. Passwords come from the env file.
2. A migration moves ownership of every object in `public` to `squid_owner`, grants `squid_app`,
   and sets default privileges. `REASSIGN OWNED BY postgres` cannot be used because `postgres`
   owns system objects, so the migration loops over `pg_class`, `pg_proc` and `pg_type` in
   `public`.
3. Each service gets its own `SQUID_DATABASE_URL` in compose. `migrate` uses `squid_migrate`.
4. Set `statement_timeout` on `squid_api`, for example 10 s. Pick the value from
   `pg_stat_statements` once roles separate the API's queries.
5. Integration tests connect as `squid_app` after migrating as the owner, so a missing grant
   fails in CI. Production keeps working throughout: the new roles only take over in step 3.

## Open questions

- Whether pgvector 0.8 is trusted in our image. If it is not, it stays a superuser bootstrap step.
- Whether any service needs `TRUNCATE`, `REFERENCES` or `TRIGGER`. Grant only what the tests show.
- The listener URL (`LISTEN`) needs no extra rights, but it should use the service's role too.
