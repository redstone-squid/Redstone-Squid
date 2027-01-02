# Record computation

**Build kind** distinguishes doors, extenders, and other mechanisms. A **record
category** defines which builds qualify by edition, kind, size, orientation,
pattern, and restrictions. For example, Java 3×3 seamless doors form a category.
A **criterion** says how to compare those builds, such as smallest or fastest.
A **record** pairs one category with one criterion and has a
stable public ID. Its wording lives in `record_titles`, one row per rules revision.

A **size series** is the categories that differ only in door size or extender
length. The website shows one criterion's records by series, or every criterion
of each category side by side. A **collection** is a list that someone curates.

A **scope** is all-time or one concrete release. A record's **result** in a
scope is its outcome there: holders with their measurements, ties, gaps in the
evidence, and frontier points. Aliases such as `up_to_date` resolve to a release
when read, so moving one republishes nothing. Members belong to a category even
if a missing measurement prevents them from competing. A record retires when no
scope has competitors.

## Add a criterion

For example, *fastest smallest* compares volume first, then speed. Swapping
those comparisons gives a different record, *smallest fastest*.

1. Add the value and comparison order to [RecordCriterion](../squid/core/records/domain/models.py).
   Choose which build kinds offer it in [record_criteria](../squid/core/records/domain/rules.py).
2. Implement the comparison in [resolve_record](../squid/core/records/domain/ranking.py).
   Decide what missing measurements mean and how to break ties. Run
   `just test tests/unit/records/domain/test_ranking.py`.
3. Check database constraints on stored criteria and [migrate](new-migration.md)
   them if needed. When existing inputs can yield different results, bump the
   [ranking version](#which-rules-produced-a-record) of the kinds affected.
4. Add the [translated label](../squid/core/vocabulary.py). Run `just generate`
   to update the API and website. Check publication with Docker using
   `just test tests/integration/records/test_public_listing.py`.

## Flying machines

A flying machine enters one category for each [Flight](../squid/core/schematics/domain/flight.py) it
can do, so a 2-way machine also competes with 1-way ones. Its speed can differ between them: where a
category needs several directions, the slowest counts. *Smallest* breaks ties by speed and *fastest*
by volume, because many machines share both. The frontier weighs the same two measures. Slimeless and Push-only are the only
restrictions with their own categories.

## Tileable doors

A tileable door competes with other tileable doors by the volume of one tile, and only for
*smallest*. Its category's size is the tile's opening. Every category it enters includes a
tileable restriction, so its tile never meets a door of one size. Without a measured tile it
doesn't compete.

## Door records across openings

An **opening** is the doorway's width, height, and depth in blocks. A flat 3×3
opening is `(3, 3, 1)`. The door's physical build volume is a separate
measurement used to rank it for *smallest*.

For a point lookup, the calculator asks each candidate for its
`configurations_at(opening)`. A fixed door contributes its measured configuration
only at its recorded opening. An **expandable door** carries a
`ExpansionFormulas` on the same build. Each variant describes which openings
it supports and how to calculate its measurements there. Several variants can
fit one opening. Squid ranks them independently and credits their owning build.
An incomplete parameterization contributes diagnostic evidence even when no
variant can establish a configuration.

Consider a family that supports square openings from 3×3 through 20×20, all
two blocks deep. A single record question, such as *smallest Java door*, can
be asked over different sets of openings:

| Term | Meaning in this example |
| --- | --- |
| Point lookup | Ask who holds the record at `(8, 8, 2)`. A fixed 8×8 door and each supported family configuration can enter. |
| Winning region | A set of openings with the same ranking and winning configurations. If a smaller fixed door wins only at 8×8, that point is its own region within the square family's span. |

A region can be one opening, a stepped line, or a multidimensional grid
subject to conditions. A point lookup supports every criterion. Across
multiple openings the calculator proves only *smallest*, and only over the
openings that one of the category's families describes, such as every 3 high door.
Each such set is a **multi-size record**. It keeps its last proven result when a
later comparison is unsupported or exceeds a limit.

`POST /v1/records/lookup` takes the record filters and an opening, and answers with
live results and the holder history reconstructed from completion dates. For example,
`{"opening":[8,8,2],"criterion":"smallest"}` selects the smallest door
at an 8×8 opening two blocks deep.

A family can have multi-size records before any fixed door or explicit lookup
causes an individual catalogue record to exist.

## From a build edit to published records

1. The [worker](../squid/core/records/application/computation/service.py) claims queued changes for one build kind. It captures the approved
   builds, both edition pins, rules revision and prior publication in a snapshot.
2. [RecordPlanner.plan](../squid/core/records/application/computation/planning.py) partitions the snapshot by edition and groups
   releases into **release groups**: releases with the same eligible builds.
   All-time is one more release group. It lists the categories to rank: every
   category the changes can affect in any release group, ranked in every release group.
   Correcting a Java door from 3×3 to 4×4 affects both openings.
   Categories come from [brackets](../squid/core/records/application/computation/brackets.py): the builds that
   compete at one size, or across all sizes for multi-size records, before restrictions narrow them.
3. The computation ranks each distinct set of competitors once, whichever releases share it, and
   [merges identical outcomes across releases](../squid/core/records/application/computation/release_history.py)
   into each record's timeline.
   For door edits or a full rebuild, it also [compares doors across opening sizes](../squid/core/records/application/doors/spans.py).
   Publication and acknowledgement of the claim share a transaction.

## Affected sets

`ScopeChanges.affected` works out, for each version scope, which category
keys a batch of changed builds can affect:

- **Old memberships.** Live categories the build was in, read from
  `record_category_memberships`. Each scoped category stores its build IDs
  once. A deleted build stays indexed until the worker processes the deletion.
- **New memberships.** Categories the build is in now, including requested
  categories.
- **Limits and sizes.** Limits come from values that builds actually
  have, and families project onto the sizes that fixed doors make concrete.
  When the set of observed limits or concrete sizes changes, every
  category at that limit or size is affected, at any size and with any
  other restrictions. "Before" is the unchanged builds plus every limit
  and size in a live key. *b*'s own old memberships are not enough: a limit
  that only *b* had can live on in a category at another size that *b* was
  never in. Doors have around 100,000 live keys but only hundreds of
  sizes and limits, so a batch reads that summary and loads only the live
  keys whose size or limit is gone.

A batch still loads every candidate of the kind, but works out, resolves and
publishes only the affected categories. Memberships are kept for
all-time and for **catalogue scopes**: every release an alias targets or once
targeted. Other releases share their release group's affected keys.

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
| `ranking_version` | The implementation of eligibility and winner selection | When the same builds can produce different results. [settings.py](../squid/core/records/infrastructure/settings.py) holds a shared version and optional ones for single kinds. |
| `title_format_version` | The implementation that names records | When the same category and criterion can produce different catalogue wording. |

Each build kind has its own active combination. When a release changes it, the worker
queues a full rebuild of that kind only. Edits to official tags do the same for the kinds they
apply to, compared through `record_input_generations.tags_digest`. They keep the rules revision,
since each revision stores its own copy of every title. A build edit advances the input generation under
the same rules revision.

## Publication

A record's results live in the `record_timeline_*` tables. `record_timeline_current`
holds one row per distinct current outcome, covering a set of releases, or null
for all-time. `record_timeline_periods` holds the holder periods reconstructed
from completion dates, in the same shape. Outcomes are interned by digest, and
`record_timeline_outcome_builds` indexes their holders and ties. Other packages
join these tables, or ask for a build's records, only through
`squid.core.records.infrastructure.reads`.

A batch publishes its whole affected set in one transaction under a per-kind
advisory lock, so a build moving between categories is atomic. Each record
stores the input generation that last published its category, and an older
batch leaves the whole category alone. A record whose periods are unchanged,
compared by fingerprint, is not rewritten. A record without competitors retires:
its timeline rows go, and the record keeps its ID, follows and archive, so a
later competitor revives it. `record_computation_runs` logs published batches.

A **headline record** is one a build holds, in some scope, without holding a broader
record: same shape and criterion, a subset of the restrictions, limits no stricter.
Every other record the build holds follows from its headline records, so screens show
these and never count records. Whether a record is a headline depends on other categories'
results, so each publication rechecks every build that held or holds a changed result,
and a full batch rechecks every holder. `record_headlines` stores the result.

Every change also appends one snapshot of the record's current outcomes to
`record_timeline_publications`, which is append-only. `GET /v1/records/{id}`
takes `at` for the reconstructed history and `as_published_at` for what Squid
showed. Snapshots from before the merge were copied from the per-record ledger.

Each batch publishes one `record_run.published` event listing, per record and
group of releases, results that appeared, revived, retired, or changed
holders. A release new to a record is compared with its nearest covered release,
so a new Minecraft release is not a new record. Notifications treat revivals as
gains, and send `record_retired` to followers of retired results.

## Queue

Work items are keyed by target: `door` for a whole kind, `door:audit`,
`door:build:12` and `door:record:<id>`. A worker claims a batch of one kind
at a time, and no other worker claims that kind while the claim lives. A full
item in the batch recomputes every category. An audit also reads every build
with pending work, and reports as drift each record and catalogue scope whose
holders, gaps, frontier or members changed outside those builds' affected sets. Rules, pin and tag changes queue plain full items,
because their differences are expected.

## Admin operations

- `POST /v1/records/{id}/recomputations` queues every criterion of the record's
  category and returns 202.
- `GET /v1/records/{id}/inspection` computes the record in one scope without
  publishing it, and compares holders, gaps and members with what is stored.
- `POST /v1/records/recomputations {kinds}` queues the audit. The worker also
  queues it daily.
- `GET /v1/records/recomputations` lists pending and failed items with their
  last error.
- `GET /v1/records/drift` lists differences the audit found.

The bot's staff rebuild still recomputes synchronously, without reporting drift.

### Comparing rule changes

In the baseline checkout, use the worker's configuration to capture approved doors,
release memberships, requested categories, and the smallest-door results.
Capture starts after database eligibility filtering. The review covers grouping and
ranking over those candidates. Changes to ingestion or SQL eligibility need separate
validation. Replay the file in the proposed checkout. Both checkouts need the tool.

```sh
uv run --locked python -m scripts.compare_record_rules capture /tmp/door-baseline.json
# Run in the checkout containing the proposed rules.
uv run --locked python -m scripts.compare_record_rules compare /tmp/door-baseline.json
```

Comparison runs offline and prints a JSON array of changed results at concrete
openings, including all-time and release scopes. Each row gives the category, release
ID, and both outcomes with holders, volumes, ties and gaps. A null outcome marks a
new or retired result. An empty array means the two versions agreed on every result.
