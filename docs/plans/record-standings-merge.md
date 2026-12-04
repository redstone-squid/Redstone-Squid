# Merge release standings into published records

Records exist twice. **Published records** (`record_titles` and the `title_*`
tables) give each version scope its own record ID. Only all-time, alias targets
and releases that already had an ID get one. **Release standings** (the
`record_timeline_*` tables) share one title ID across every release of an edition.
They store outcomes over release ranges and are computed by a second ranking
pass. Both are published in the same batch. This plan leaves one model and one
computation. Nothing deploys until every step is done, so steps do not need to
stay compatible with each other.

## Findings

- **Two rankings.** `compute_snapshot` and `compute_release_periods` both rank
  the pinned release. `f9725a71b` was needed only because their measurement
  snapshots had drifted apart. The backstop checks only the first ranking.
- **The second ranking ignores affected sets.** It re-ranks every release
  population of the kind on every batch, including single-build edits.
- **Standings borrow from records.** `_name_standings` takes names from any
  `RecordDefinition` of a matching record. `_legacy_publication` reads
  `title_ledger` through `Record.version_id`.
- **History is stored four times.** Reconstructed: `title_holder_history`,
  `record_timeline_periods`. As published: `title_ledger`,
  `record_timeline_publications`.
- **The browser does the merge.** `RecordDetail` combines sibling records with
  standing coverage through its `legacy` map. There are two URL schemes.

## Target model

- A **title** is `(build_kind, category_key, criterion)`. The category key
  already includes the edition. `record_titles` loses `version_id` and is the
  only identity table. Names stay in `title_definitions`, one per rules revision.
- A **scope** is all-time or a set of concrete releases. Aliases resolve to a
  release when read, so moving one republishes nothing.
- `title_results`, `title_holders` and `title_tied_builds` hold one current
  result per title and scope. `releases INT4MULTIRANGE` is null for all-time,
  and no two of a title's rows overlap. Holders stay normalized: build pages,
  search, tag filters and creator filters query them.
- `title_holder_history` and `title_ledger` gain the same `releases` column. A
  ledger publication writes one row for each distinct outcome. When a run of
  releases loses its holders, it gets a retired row. The ledger is the only
  record of what Squid showed. The timeline archive and its baseline fold into
  it.
- Old record IDs survive. The merged title keeps the all-time record's ID, or
  the lowest ID if there is no all-time record. `record_title_redirects`
  maps every other old ID to its title and release, for links and
  subscriptions.
- The computation and the API share one typed outcome: holders with their
  measurement snapshots, ties, gaps, history completeness and frontier points.

Door regions and registered width ranges are keyed by query, not by record ID,
and stay as they are.

## Steps

1. **Type the outcome.** Replace the JSON dict in `ReleasePeriod` and
   `ReleaseStanding` with `StandingOutcome`. Remove
   `GET /v1/records/{id}/releases/{version}`, which returns the raw dict and has
   no callers. Done.
2. **One computation.** `compute_snapshot` ranks each release population and
   all-time once, pruned to the category keys affected in any population.
   Release periods are merged from those results, and the second ranking is
   gone. Done. An incremental batch still generates each population's
   categories twice: once to find affected keys, once to rank them.
   Release history now follows published holder history, so ties no longer
   split a period.
3. **Range-aware storage.** In one migration, merge `record_titles` by title,
   write redirects, add `releases` to results, history and ledger, and move the
   timeline rows into them. Drop the `record_timeline_*` tables. Publication
   diffs and fingerprints work per title and scope. Retirement is per scope;
   a title retires when it has no rows.
4. **Readers.** Listings, categories, series, choice counts, build pages, tags,
   suggestions, search projection, the bot browser, exports and the submission
   preview all resolve a scope to `all_time` or one release, then filter on
   `releases @> v`. Search indexes each title at all-time and at each alias
   target. Older releases are reached by browsing.
5. **Events and notifications.** `RecordChange` names a title and the releases
   that changed (null for all-time). A subscription names a title and a scope
   key: `all_time`, an alias name or a release ID. An alias subscription fires
   when its target is among the changed releases. Drift, backstop, inspection
   and `door:record:<id>` work items move to titles.
6. **API and web.** `GET /v1/records/{id}?version=` serves any scope, including
   `at` and `as_published_at`. `/v1/records/standings/{version}` becomes the
   listing's `version` filter. Old IDs redirect. One record page, whose version
   picker comes from coverage, and no `legacy` map.
7. **Docs.** Rewrite `record-computation.md` around titles and scopes, and
   move this plan to `completed/`.

## Verification

- A rebuild from an empty catalogue, then a single-build edit, publishes
  identical results at all-time, `up_to_date` and an older release. The
  backstop reports no drift.
- Every old record URL and subscription reaches the same title and scope.
- `as_published_at` before and after the migration returns what the old ledger
  and archive returned.
