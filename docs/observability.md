# Service health and tracing

## Is the service ready?

Check `/livez` for the process and `/readyz` for the database and schema. In
Compose the API listens on port 8000, the bot on 8001 and the worker on 8002.
The API can fall back to local rate limiting during a Redis outage.

Worker readiness also checks that its critical jobs are still scheduled. It does
not detect a stalled queue. The worker logs a warning when a record refresh has
waited an hour or been tried three times. A claimed rebuild retries after 15
minutes without a checkpoint or four hours of running.

## Trace a request

Start the `observability` profile and set `SQUID_OBSERVABILITY_ENABLED=true`.
Grafana listens on `127.0.0.1:3000`. Set `GRAFANA_ADMIN_PASSWORD` or change the
admin password at first login. Use an SSH tunnel or an authenticated reverse
proxy for remote access.

In Grafana Explore, select Tempo and substitute the API response's `Request-Id`
in `{ span.squid.request_id = "my-request.id_01" }`. Tempo keeps sampled traces
for 7 days. Prometheus keeps metrics for 30 days.
Compose samples 20% of root traces by default. Set
`SQUID_OBSERVABILITY_SAMPLE_RATIO` to adjust it. Tempo span metrics and service
graphs reflect the sample.

- With the edge overlay, an API-backed catalogue page shares a trace ID across
  Astro (service suffix `-web`) and the API. On 10% of sampled page loads,
  linked browser spans report time to first byte, DOM completion and the first
  error category. They omit cookies, URLs, messages and stacks.
- Workers trace each claimed job. Database and HTTP calls outside a request or
  job have no trace. For exceptions, check [stored reports](error-reports.md).
- Use `just logs api` for API logs and the [deployment journal](deployment.md)
  for migrations. Docker rotates logs per container. Forward them separately
  if they need to survive container replacement.

## Why is a record missing from search?

Discord checks [index coverage](../squid/core/search/infrastructure/coverage.py)
on short or empty record pages. “Records are still being indexed” means some
record is pending or missing. It can be unrelated to the query.

Check two [worker metrics](../squid/worker/queue_health.py) with telemetry enabled.

- `squid.search.missing_current_records` counts current all-time and release
  results without a search document.
- `squid.search.oldest_pending_record_age` measures seconds since the oldest
  pending request. If it keeps rising, [inspect the worker](error-reports.md#debug-a-failed-background-job).
  In November 2026 a migration queued about 579,000 requests, only 45,000 of
  which needed work. See `57b752189` and `8134e5d52`.

If both are zero, check the [matching fields](plans/completed/search-index-redesign.md)
and sort order. Each [ranking branch](../squid/core/search/infrastructure/repository.py)
contributes at most 200 candidates. Explicit sorts and filter-only queries
page through every match.
