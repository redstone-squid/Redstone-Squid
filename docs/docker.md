# Deploy Redstone Squid

Start with the [Compose setup guide](public/docker.md) for a new instance.
Keep the production `.env` on the host and use the same database credentials
across the services.

## Production releases

After CI passes on master, GHCR's `release:production` points to the tested
amd64 app, worker and website images. The VPS checks every five minutes.
Keep the checkout current when scripts, Compose files or host mounts change.
Use `docker login ghcr.io` with `read:packages` for private packages.

### Blue-green deployment on the primary VPS

Start with the running Compose stack and gateway configuration below.
Keep the database, Redis, pgweb and shared networks running. Allow enough
memory and database connections for two HTTP pairs. Use migrations that
both releases can read and write. Rollback never undoes migrations.

Once CI has published the website digest, run these once in `~/vps-infra`:

```sh
scripts/deploy-gateway.sh
scripts/deploy-redstone.sh
```

The first command recreates Caddy with a read-only mount of
`.deploy/gateway`. The second deploys and enables the primary VPS user
timer. Check it with `systemctl --user list-timers redstone-release.timer`
and `journalctl --user -u redstone-release.service`. Do not add a cron job.

The poller migrates, stages a named API and website, and checks container
health and their connection. Caddy reloads both routes together. Public
`/readyz` and `/` must return 200 from the new slot before the singleton
bot and worker restart. The bot reconnects. After 30 seconds the previous
pair stops and stays available for one rollback.

Run **`just rollback`** in the Squid checkout to switch back without GHCR.
A failed cutover also restores the serving release. The poller skips the
reverted images until a different release arrives. Failures before cutover
retry on the next poll. Inspect `.deploy/edge.json` for container names
and use `docker logs NAME`. Preserve the state directory and stopped pair.
Avoid Compose up/down for managed services or pruning stopped containers.

### Standalone API and bot

For a host without the shared gateway, schedule this command from the
checkout with cron every five minutes. It replaces the API in place.

```sh
bash scripts/pull-release.sh ghcr.io/redstone-squid/redstone-squid/release:production
```

## Shared gateway

The host provides Caddy, TLS, DNS, and the external Docker network `edge`.
Before the first rollout Caddy uses `redstone-api:8000` and `redstone-web:4321`.
Each rollout switches both upstreams to named containers. Set these values in `.env`.

```dotenv
COMPOSE_PROJECT_NAME=redstone-squid
COMPOSE_FILE=compose.yml:deploy/compose.edge.yml
SITE_URL=https://squid.your-domain.com
```

The edge configuration starts the website and loopback-only pgweb, attaches
the API to the proxy network, and removes the API's host port. Create the
`edge` network if the host does not already provide it. For same-origin browser
authentication, the site's `API_BASE_URL` defaults to `SITE_URL`.

The website renders pages by calling the API itself, so the API sees the website rather
than the visitor. The website forwards each visitor's address in `X-Forwarded-For` and calls
the API container directly (`API_INTERNAL_URL`), since Caddy would replace that header. The
API trusts the header from Docker's default address pools
(`SQUID_API_TRUSTED_PROXY_IPS`); if the host's Docker uses other pools, set it to them, or
every visitor shares one rate-limit quota.

Use plain `docker compose` commands to load the file list from `.env`.
The poller appends the image override to the host's file list.

## Health and logs

The API serves `/livez` and `/readyz` on port 8000 by default. The bot and worker
serve the same endpoints inside their containers on ports 8001 and 8002.
Readiness checks include the database and schema. The API can fall back to
local rate limiting while Redis is unavailable.

Use `docker compose logs -f api bot worker migrate` to follow application and migration
output. Docker's `local` logging driver rotates logs per container. For retention across
container replacements, configure log forwarding to your backend. The optional
OpenTelemetry collector handles traces and metrics.

With the edge overlay, `SQUID_OBSERVABILITY_ENABLED=true` also enables Astro
request traces. Astro sends them to the same collector, using the `-web`
service name suffix and the configured sampling ratio. Start the collector
with the `observability` profile. To check propagation, open an API-backed
catalogue page and look for the same trace ID in the web and API spans.
Queue workers trace each claimed job, not each poll, and database or HTTP calls
outside a request or job are not traced.
The `observability` profile also runs Tempo (traces, 14 days), Prometheus
(metrics, 30 days) and Grafana with both as data sources. Grafana listens on
`127.0.0.1:3000`; reach it through an SSH tunnel or a reverse proxy with its own
authentication. Set `GRAFANA_ADMIN_PASSWORD`, or change the `admin` password at
first login. To find a sampled API request by the `Request-Id` a caller received,
open Tempo in Grafana Explore and run
`{ span.squid.request_id = "my-request.id_01" }` with the actual ID.

Worker readiness checks dependencies and the critical scheduler loops. Record
refresh health uses the pending queue age, retry count, and active rebuild
progress age. A claimed rebuild retries if it goes 15 minutes without a
checkpoint or runs for four hours.

On 10% of catalogue page loads that have a sampled server trace, the browser
reports time to first byte, time to DOM completion, and the category of its
first uncaught JavaScript error or unhandled promise rejection, if one occurs.
The site sends these reports without cookies, URLs, error messages, or stacks.
The same-origin endpoint caps report size and volume per web process and exports
browser spans with a link to the page span. The web trace sampler also applies
to these spans.

For optional media workers, see [Media processing deployment](media-processing.md).
