# Stored error reports

With `diagnostics.error.read`, open `/errors reference:0a1b2c3d4e5f` in
Discord or run `squid errors show 0a1b2c3d4e5f`. Keep the report private.
The exception message and traceback can contain unredacted input and internal paths.

Use the 12-character reference from the error card or the full correlation ID
from logs or the HTTP `Request-Id` header. Discord also accepts an ID prefix.
Each report names its trigger (`SearchScreen > open-build`), the pressed control's label,
the `squid/` line that failed and the running commit. Lookup returns the newest match. If several reports match, check the time and
origin before drawing conclusions.

| Task | Discord | HTTP |
| --- | --- | --- |
| Browse recent failures | `/errors` | `GET /v1/diagnostics/errors` |
| Find abandoned work | Toggle **Work lost only** | `GET /v1/diagnostics/errors?work_lost=true` |
| Read a traceback | Open a report | `GET /v1/diagnostics/errors/{reference}` |

## Debug a failed background job

1. Run `squid errors list --work-lost` for jobs that exhausted their retries
   or were rejected. Use `squid errors list` to include failures that may recover.
2. Run `squid errors show <reference>`. For `surface=background_job`, look up
   the job named by `origin` in [the worker schedule](../squid/worker/app.py).
   [The supervisor](../squid/runtime.py) catches exceptions from periodic runs
   and schedules the next run. For `surface=log`, `origin` names the logger.
   Queue consumers can catch a failure and continue the batch.
3. Match `correlation_id` and the timestamp against worker logs. A single run
   can process several items. Check the build, event or resource ID on the
   log line before investigating that item. See [Trace a worker change](operator-commands.md#trace-a-worker-change)
   for the originating request and earlier attempts on tracked queues.

For example, if build 42 has no preview, inspect its [publication queue](../squid/core/schematics/infrastructure/render_jobs.py).

```sql
SELECT attempts, available_at, claimed_at, dead_at, last_error
FROM schematic_render_queue
WHERE build_id = 42;
```

A non-null `dead_at` means automatic retries have stopped. Otherwise,
`available_at` includes the retry delay and `claimed_at` shows when a worker
claimed the item. A missing row can mean the job finished successfully, even
without publishing a preview. [The preview worker](../squid/worker/rendering.py)
also completes skipped renders. Look for `Skipped schematic preview publication`
and `squid.schematic.render_skip_reason` in the logs.

For other dead letters, follow the retry decision in the
[domain event dispatcher](../squid/core/events/dispatcher.py) or
[search projection worker](../squid/core/search/infrastructure/projection.py).

## If the report is missing

[Report storage](../squid/core/diagnostics/application.py) is best effort.
Database outages and write timeouts can leave only process logs. Expired and
unknown references both return 404. The worker periodically deletes expired rows.

[Log capture](../squid/core/diagnostics/log_capture.py) queues records at ERROR
or higher with an attached exception. A full queue drops the oldest entries
and logs a warning. A report can have an empty log tail if the correlation ID
was first assigned when handling the error.

When adding a handler, capture before logging and pass `extra=captured()`
on the log line to avoid duplicates. A queue consumer that permanently
abandons work can use `logger.exception(..., extra=work_lost())` instead.

## Configuration

| Variable | Default | Effect |
| --- | ---: | --- |
| `SQUID_DIAGNOSTICS_RETENTION_HOURS` | 168 | Hours a report stays readable |
| `SQUID_DIAGNOSTICS_LOG_TAIL_RECORDS` | 50 | Lines per correlation ID, zero disables buffering |
| `SQUID_DIAGNOSTICS_MAX_TRACEBACK_CHARS` | 20000 | Characters kept from the end of the traceback |
| `SQUID_DIAGNOSTICS_CAPTURE_LOGGED_ERRORS` | true | Also store exceptions caught and logged by consumers |
| `SQUID_DIAGNOSTICS_LOG_CAPTURE_QUEUE` | 256 | Pending reports before older entries drop |
