# Record computation

A **category** groups eligible builds by edition, kind, and features such as opening
and restrictions. The **criterion** says how to compare them, such as smallest or
fastest. Each **record** has a stable ID for one category, criterion, and version
scope. A current-version catalogue record also identifies the concrete Minecraft
release. Advancing an edition’s pin retires its previous release’s records.

A **title** names a record. A **result** identifies its holders, ties and gaps in
the evidence. Members belong to the category even if a missing measurement
prevents them from competing. A record retires when it has no result.

## From a build edit to published records

1. The [worker](../squid/core/records/application/services.py) claims queued changes for one build kind. It captures the approved
   builds, both edition pins, rules revision and prior publication in a snapshot.
2. [RecordPlanner.plan](../squid/core/records/application/planning.py) partitions the snapshot by edition, then discovers
   categories separately for all-time and that edition’s pinned release. Its plan
   lists categories to rank and every category where old results can retire.
   Correcting a Java door from 3×3 to 4×4 can affect both openings.
3. The computation ranks the planned categories and, for door edits or a full
   rebuild, compares expandable and fixed doors across opening sizes. Publication
   and acknowledgement of the claim share a transaction.
4. Registered width ranges have a separate worker. Enqueuing door work also
   queues every registered range through [a database trigger](../squid/core/persistence/postgres_entities/functions/enqueue_registered_door_ranges.sql). Each
   refresh captures its own inputs and can finish independently of the catalogue.

## Affected sets

`ScopeCategories.affected` works out, for each version scope, which category
keys a batch of changed builds can affect:

- **Old memberships.** Live categories the build was in, read from
  `record_category_memberships`. Each scoped category stores its build IDs
  once. A deleted build stays indexed until the worker processes the deletion.
- **New memberships.** Categories the build is in now, including requested
  categories.
- **Thresholds and sizes.** Thresholds come from values that builds actually
  have, and families project onto the sizes that fixed doors make concrete.
  When the set of observed thresholds or concrete sizes changes, every
  category at that threshold or size is affected, at any size and with any
  other restrictions. "Before" is the unchanged builds plus every threshold
  and size in a live key. *b*'s own old memberships are not enough: a threshold
  that only *b* had can live on in a category at another size that *b* was
  never in.

A batch still loads every candidate of the kind and generates every category,
but resolves and publishes only the affected ones. Only all-time and the
pinned version are maintained. A full recompute retires records in any other
version, so a pin change retires the old pin's records.

## Which rules produced a record?

Each computation run references one row in `rules_revisions`. Its three fields
answer different questions:

| Field | What it identifies | When to change it |
| --- | --- | --- |
| `rules_source_digest` | The rules source adopted for the catalogue | When adopting a new source. The original digest is pinned in code, independently of edits to [the rules guide](door-rules.md). |
| `ranking_version` | The implementation of eligibility and winner selection | When the same builds can produce different standings. |
| `title_format_version` | The implementation that names records | When the same category and criterion can produce different catalogue wording. |

Activating a different combination queues a full rebuild for each build kind.
A build edit advances the input generation under the same rules revision.
Door point evidence and registered width-range snapshots also carry calculator
versions local to those evidence formats.

## Publication

`title_results` holds one current result per record, updated in place, so a
result ID is stable while its record lives. A batch publishes its whole
affected set in one transaction under a per-kind advisory lock, so a build
moving between categories is still atomic. Each record row stores the input
generation it was last published or retired from, and an older batch leaves
it alone. Unchanged results, compared by a per-record fingerprint, only record
the check. `record_computation_runs` is a log of published batches. Results
and drift rows name the run that wrote them.

A record with no competitors has no result. Retirement deletes the result and
membership rows in the same transaction, closes the open holder period, and
sets `retired_at`. The record row and its holder history remain, so former
holders and subscriptions keep linking to it, and a later competitor revives
it with the same public ID. `records_get` shows a retired record with its
history. `ResolutionStatus` is gone. An empty `RecordResolution` means no
competitor, which also covers live lookups and range regions.

Each batch publishes one `record_run.published` event listing records that
appeared, revived, retired, or changed holders. Notifications treat revivals as
gains, and send `record_retired` to followers of retired records.

## Queue

Work items are keyed by target: `door` for a whole kind, `door:backstop`,
`door:build:12` and `door:record:<id>`. A worker claims a batch of one kind
at a time, and no other worker claims that kind while the claim lives. A full
item in the batch recomputes every category. A backstop also reads every build
with pending work, and reports as drift each changed record outside those
builds' affected sets. Rules, pin and tag changes queue plain full items,
because their differences are expected.

## Admin operations

- `POST /v1/records/{id}/recompute` queues every criterion of the record's
  category and returns 202.
- `GET /v1/records/{id}/inspection` computes the record fresh without
  publishing it, and compares holders, gaps and members with what is stored.
- `POST /v1/records/recomputes {kinds}` queues the backstop. The worker also
  queues it daily.
- `GET /v1/records/recompute-queue` lists pending and failed items with their
  last error.
- `GET /v1/records/drift` lists differences the backstop found.

The bot's staff rebuild still recomputes synchronously, without reporting drift.
