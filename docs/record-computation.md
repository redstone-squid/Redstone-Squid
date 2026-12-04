# Record computation

A **category** groups eligible builds by edition, kind, and features such as opening
and restrictions. The **criterion** says how to compare them, such as smallest or
fastest. Each **record** has a stable ID for one category, criterion, and version
scope. A release standing uses a title ID shared by all concrete releases of
that category and criterion. Moving a version alias changes the scope it selects.

A **title** names a record. A **result** identifies its holders, ties and gaps in
the evidence. Members belong to the category even if a missing measurement
prevents them from competing. A record retires when it has no result.

## Door records across openings

An **opening** is the doorway's width, height, and depth in blocks. A flat 3×3
opening is `(3, 3, 1)`. The door's physical build volume is a separate
measurement used to rank it for *smallest*.

For a point lookup, the calculator asks each candidate for its
`configurations_at(opening)`. A fixed door contributes its measured configuration
only at its recorded opening. An **expandable door** carries a
`DoorParameterization` on the same build. Each branch describes which openings
it supports and how to calculate its measurements there. Several branches can
fit one opening. Squid ranks them independently and credits their owning build.
An incomplete parameterization contributes diagnostic evidence even when no
branch can establish a configuration.

Consider a family that supports square openings from 3×3 through 20×20, all
two blocks deep. A single record question, such as *smallest Java door*, can
be asked over different sets of openings:

| Term | Meaning in this example |
| --- | --- |
| Point lookup | Ask who holds the record at `(8, 8, 2)`. A fixed 8×8 door and each supported family configuration can enter. |
| Width range | Hold height at 8 and depth at 2 while varying width. The square family intersects that range only at width 8. |
| Winning region | A set of openings with the same resolution and winning configurations. If a smaller fixed door wins only at 8×8, that point is its own region within the square family's span. |

A region can be one opening, a stepped line, or a multidimensional grid
subject to conditions. A point lookup supports every criterion. Across
multiple openings the calculator currently proves *smallest*. It reports
unsupported proofs and exceeded limits explicitly. A failed check keeps the
last exact regional publication available, alongside the latest attempt.

Both lookup endpoints take the record filters directly. For example,
`{"opening":[8,8,2],"criterion":"smallest"}` selects the smallest door
at an 8×8 opening two blocks deep.

| POST endpoint | Query | Answer |
| --- | --- | --- |
| `/v1/records/lookup` | `opening` | Live standings and holder history reconstructed from completion dates |
| `/v1/records/lookup` | `height`, optional `depth`, `minimum` and `maximum` widths | Live smallest-record width ranges |
| `/v1/records/lookup/published` | Record filters | Latest regional attempt and last publication, or `null` if unknown |
| `/v1/records/lookup/published` | Record filters and `opening` | Awards Squid published at that opening, oldest first, or `[]` if none |

A family can have published regions before any fixed door or explicit lookup
causes an individual catalogue record to exist.

## From a build edit to published records

1. The [worker](../squid/core/records/application/computation/service.py) claims queued changes for one build kind. It captures the approved
   builds, both edition pins, rules revision and prior publication in a snapshot.
2. [RecordPlanner.plan](../squid/core/records/application/computation/planning.py) partitions the snapshot by edition and groups
   releases into **populations**: releases with the same eligible builds.
   All-time is one more population. It lists the category keys to rank: every
   key the changes can affect in any population, ranked in every population.
   Correcting a Java door from 3×3 to 4×4 affects both openings.
3. The computation ranks each population once, publishes the result under
   every version scope with record IDs that the population serves, and
   [merges identical outcomes across releases](../squid/core/records/application/computation/release_history.py).
   For door edits or a full rebuild, it also [compares doors across opening sizes](../squid/core/records/application/doors/region_computation.py).
   Publication and acknowledgement of the claim share a transaction.
4. [Registered width ranges](../squid/core/records/application/doors/range_publication.py) have a separate worker. Enqueuing door work also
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
but resolves and publishes only the affected ones. The worker maintains all-time
records, alias targets, and releases with existing record IDs. This preserves
links and standings when an alias moves. The Records version picker also offers
other releases with compatible builds, using their stored standings directly.

## Release aliases

`up_to_date` follows the newest catalogued release of each edition. Staff with
`record.entry.rebuild` can set a server alias with
`PUT /v1/records/versions/aliases/{name}?edition=Java` and a JSON body containing
`version_id`. The update queues a catalogue refresh. Multiple aliases can share
one release. Listing and export routes accept an alias or concrete ID as
`version`. Search accepts the same keys as `record_version:`.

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

Release standings keep their own append-only publication history. On a
change, one snapshot per shared title records the outcome coverage across
its releases. The archive starts with a baseline of the existing standings.
The release standings API accepts `at` for reconstructed history and
`as_published_at` for what Squid showed, including the original ledger
before the baseline.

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
