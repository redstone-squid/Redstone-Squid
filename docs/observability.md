# Service health and tracing

The API serves `/livez` and `/readyz` on port 8000 by default. The bot and worker
serve the same endpoints inside their containers on ports 8001 and 8002.
Readiness checks include the database and schema. The API can fall back to
local rate limiting while Redis is unavailable.

Use `just logs api` for the serving API and the [deployment journal](deployment.md)
for migrations. Docker's `local` logging driver rotates logs per container. For retention across
container replacements, configure log forwarding to your backend. The optional
OpenTelemetry collector handles traces and metrics.

With the edge overlay, `SQUID_OBSERVABILITY_ENABLED=true` also enables Astro
request traces. Astro sends them to the same collector, using the `-web`
service name suffix. Compose samples 20% of root traces by default. Set
`SQUID_OBSERVABILITY_SAMPLE_RATIO` to adjust it. Tempo span metrics and service
graphs reflect the sample. Start the collector
with the `observability` profile. To check propagation, open an API-backed
catalogue page and look for the same trace ID in the web and API spans.
Queue workers trace each claimed job, not each poll, and database or HTTP calls
outside a request or job are not traced.
The `observability` profile also runs Tempo (traces, 7 days), Prometheus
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
