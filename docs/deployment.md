# Production deployments

Run these in `~/code/Redstone-Squid` on the primary VPS. For a separate instance,
use the [Compose guide](public/docker.md).

| Command | Result |
| --- | --- |
| `just status` | Active and rollback revisions, service health and the last 20 events in UTC |
| `just logs api` | Follow the serving container. Also accepts `web`, `bot` and `worker` |
| `just deploy` | Check the production channel now |
| `just rehearse` | Build the checkout and test a fresh database snapshot without deploying |
| `just deploy-local` | Build and deploy the VPS checkout, including uncommitted changes |
| `just rollback` | Restore the previous pair and singleton images offline |
| `journalctl --user -u redstone-release.service -n 100` | Inspect the last scheduled run |

## Normal rollout

On pushes to `master`, CI builds and smoke tests the amd64 app, worker and
website alongside the other checks. Once the smoke test and required checks
pass, CI publishes the three digests and Git revision on GHCR's
`release:production`. Playwright failures appear in CI but do not delay rollout.
The user timer checks every five minutes. Update the VPS checkout separately
when deployment code, Compose files or host mounts change.

`just deploy-local` reads the GHCR production marker, then builds the app, worker
and website with Docker’s cache. It skips CI and publishes nothing. The timer
keeps the local build until the published image digests change.

Before applying pending migrations, both paths run the candidate against a
fresh dump of the serving database. `just rehearse` runs this check on demand,
even without pending migrations. The dump streams into disposable PostgreSQL.
Allow 1.5 times the database size plus 4 GiB free on Docker's volume filesystem.
The rehearsal has 30 minutes and 1 GiB per container, with 3 GiB for PostgreSQL during snapshot restore. It runs migrations, tag
sync, API and catalogue checks on loopback without production credentials,
mounted storage or delivery workers. It doesn't test live locks or rollback.

The new website starts before migration. Only incompatible migrations stop
the serving API, bot and worker. Caddy answers 503 with `Retry-After` during that gap.
After migration and tag sync, Caddy switches both routes once the new pair is
healthy. Public checks verify the new slot before restarting the bot and worker.
After 30 seconds the old pair stops. Allow resources for both pairs during cutover.

Set `compatible_with_parent = True` in a new migration only after checking that
the previous release can still read and write the upgraded schema. Rollback
readiness requires every intervening upgrade to declare compatibility.

The tag sync does nothing unless `squid/core/tags/official.py` changed. Then it queues a full record
rebuild and indexes every build again, which takes hours, so group tag edits into one release.
It stops the deploy before cutover if the database has an official tag that git doesn't declare.

## Search storage rollout

Deploy `a8af5c8f7` first so the serving and rollback readers can use shared
restriction names without `search_values.id`. Then deploy the new writer.
Recreate Tempo with the updated configuration to apply seven-day retention.
After the writer switches, run the following from the checkout. The script
compares tag spellings before deleting redundant copies in small transactions.
It can be interrupted and rerun.

```sh
docker compose exec -T db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < scripts/migrations/compact_record_restrictions.sql
```

After the hourly activity purge and autovacuum, compare live rows and allocated
space with `pg_stat_user_tables` and `pg_total_relation_size`. PostgreSQL can
reuse freed pages. Reserve a table rewrite for a maintenance window if the
filesystem actually needs the space.

## Splitting and merging search documents

Migrations `c41f7a9be260`, `e27d5b90c4f8`, `d94e0b7c3a15` and `b52c8e4f1d07` take one to three minutes each on a
copy of production.
The previous release cannot use the new schema, and `just rollback` cannot return to it. Until the
new release takes over, search is broken, and saving a build in the old one drops its unofficial
tag names. Stop the worker and bot before deploying, and don't edit builds on the website meanwhile.

```sh
docker stop redstone-squid-worker redstone-squid-bot
```

They rewrite or empty much of the search tables, and searches stay several times slower until those are
vacuumed. Do it right after deploying instead of waiting for autovacuum:

```sh
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "VACUUM ANALYZE search_values, search_documents, search_document_contents"'
```

## Schematic analyses

After a release that changes `nucleation` or `ANALYSIS_SCHEMA_VERSION`, analyze stored schematics again.
Until then they keep their old block counts and signs, and duplicate checks miss them.

```sh
docker exec -it redstone-squid-worker python -m squid.worker.reanalyze --dry-run
docker exec -it redstone-squid-worker python -m squid.worker.reanalyze
```

The bot can stay up. Each file is saved separately, so an interrupted run continues where it stopped.
Files that fail keep their old analysis, are listed at the end, and make the command exit with status 1.
Builds whose blocks or size changed get a new preview. Drafts keep the analysis they were uploaded with, so
run it again once drafts from the previous release have been submitted.

## Recovery

- **Bad release** — Run `just rollback`, then `just status`. Migrations stay
  applied. Both revisions must support the migrated schema.
- **Failed deploy** — Check the journal. A failed rehearsal leaves services running.
  A failed cutover restores the serving release. Both hold the published
  images until a different set is published. After fixing a transient failure,
  run `python3 deploy/release.py retry` to retry only the held images.
- **Interrupted deploy** — Run `just deploy`. Recovery runs under the same
  lock before contacting GHCR. Check the public catalogue and `/readyz`.

Preserve `.deploy/`, the stopped rollback containers and their images. Avoid
global pruning and Compose up/down on the managed stack. The deployer removes
retired pairs and releases image references unused by either retained version.

## First installation

Start with the running Compose stack, including Redis, database, API, website,
bot and worker. Use Linux, Python 3.11+, Docker Compose, curl 7.84+ and just.
Keep secrets in the host's `.env`. Preserve any resource-pack and attachment
overlays in the file list before the edge overlay.

```dotenv
COMPOSE_PROJECT_NAME=redstone-squid
COMPOSE_FILE=compose.yml:deploy/compose.edge.yml
SITE_URL=https://redstonesquid.com
```

The edge overlay uses the external `edge` network. Browser requests use
`SITE_URL`. Each website calls its paired API directly and forwards client IPs.
For custom Docker address pools set `SQUID_API_TRUSTED_PROXY_IPS` accordingly.

After CI publishes a labeled release, use `docker login ghcr.io` with
`read:packages` for private packages. Follow the Redstone section of
`~/vps-infra/README.md` to install Caddy, the timer and optional ntfy alerts.
Check `systemctl --user list-timers redstone-release.timer` and `just status`.

## Database backup and restore

Run from the checkout. Store the archive off-host with restricted access.
Back up local object storage, host configuration and secrets separately.

```sh
umask 077
mkdir -p "$HOME/backups"
dump="$HOME/backups/squid-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$dump"
docker compose exec -T db pg_restore --list < "$dump" > /dev/null
```

Rehearse recovery into a **new database** on a compatible pgvector server.
The following uses the local database service and stops if the name exists.

```sh
docker compose exec -T db sh -ec '
  createdb -U "$POSTGRES_USER" squid_recovery
  pg_restore -U "$POSTGRES_USER" --exit-on-error --no-owner -d squid_recovery
' < "$dump"
```

Verify schema revision, record counts and referenced objects. For disaster
recovery pause the timer and all writers, reconcile writes since the backup
and bring up a fresh stack against the verified database. Keep the original
database until the recovered stack passes readiness and catalogue checks.

See [observability](observability.md) and [media processing](media-processing.md)
for optional services.
