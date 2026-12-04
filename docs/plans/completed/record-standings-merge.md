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
  already includes the edition. One table holds titles. Names stay in
  `title_definitions`, one per rules revision.
- A **scope** is all-time or a set of concrete releases. Aliases resolve to a
  release when read, so moving one republishes nothing.
- A title's current standing is one row per distinct outcome, covering
  `releases INT4MULTIRANGE`, null for all-time. No two of a title's rows
  overlap. Reconstructed holder periods and published snapshots use the same
  shape. Holders are indexed per outcome, so build pages, search, tag filters
  and creator filters can find a build's titles.
- A title takes its all-time record's ID, or the lowest ID if there is no
  all-time record, so all-time links keep working. Other old record IDs are a
  clean break, decided with the maintainer: follows were migrated in step 5,
  and links to per-release records stop resolving.
- The computation and the API share one typed outcome: holders with their
  measurement snapshots, ties, gaps, history completeness and frontier points.

The `record_timeline_*` tables already have this shape for releases. They
grow until they hold everything, readers move to them one at a time, and then
the old tables go. Every commit keeps a working tree.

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
3. **Complete the timeline.** Store all-time standings with null releases and
   index holders and ties per outcome. Done. No client reads door evidence or
   frontier configurations, and inspection recomputes them, so they are not
   carried over. Frontier entrants return with events in step 5.
4. **Readers.** Move listings, categories, series, choice counts, build pages,
   tags, suggestions, the search projection, the bot browser, exports and
   the submission preview to titles. Each resolves a scope to all-time or one
   release and filters on `releases @> v`. Search indexes each title at
   all-time and at each alias target. Older releases are reached by browsing.
   Done. Lists with no version key show all-time and link with their scope.
   Build pages find a build's titles through the outcome index. Search
   documents are keyed `record:<title>` and `record:<title>@<version>`, and
   triggers on the timeline and the aliases queue them. The bot browser
   needed nothing beyond the listing.
   `get_latest_record`, `get_record_history` and `get_published_record` stay
   only for tests of per-version publication and go in step 7.
5. **Events and notifications.** Derive `RecordChange` from timeline diffs,
   naming a title and the releases that changed (null for all-time). A
   subscription names a title and a scope key: `all_time`, an alias name or a
   release ID. An alias subscription fires when its target is among the
   changed releases. Drift, backstop, inspection and `door:record:<id>` work
   items move to titles. Done. Decided with the maintainer:
   - A release new to a title compares with its nearest covered neighbour, so a
     new Minecraft release is not announced as a new record.
   - Releases sharing one change form one `RecordChange`. A notice links
     all-time when a merged change covered it, else the newest release.
   - Creator and filter follows without a scope hear every scope. Limiting
     them to chosen scopes is a possible follow-up.
   - A release record was pinned to its release, so its migrated follows
     watch that release ID, never an alias. Mixing the two is a bug.
   - Drift and inspection still read the per-scope results for members and
     gaps; step 7 has to keep membership per scope or derive it.
6. **API and web.** `GET /v1/records/{id}?version=` serves any scope, including
   `at` and `as_published_at`. Done. The standings endpoints are gone, and
   `/records/{edition}/releases/{version}` redirects to the list at that
   release or, with `?title=`, to the record. Decided with the maintainer:
   - The record page is addressed by title with `?version=`, all-time when
     omitted. Links from the list carry the list's scope. The version picker
     comes from coverage, so the `legacy` map goes.
   - The record page has a **By release** section: one line per run of
     releases sharing an outcome, with its holders and measurements.
   - A scope without holders says so and links to its last holder.
   - The build page lists each title once, with the scopes the build holds it
     in, such as *all-time · up to date · 1.19–1.21*.
7. **Contract.** Copy `title_ledger` into the publication archive, keep
   category membership per scope for drift and inspection, point follows at
   titles, and drop `record_titles`' version scope and the `title_*` result,
   holder, history and ledger tables. Stop publishing per version scope. Rewrite `record-computation.md`
   around titles and scopes, and move this plan to `completed/`. Done:
   - The ledger is replayed into the archive, one snapshot per publication
     time holding every scope's latest state.
   - `record_category_memberships` already kept members per scope, so it stays.
     Drift compares the timeline's current outcomes with the computed records.
   - `record_titles` folded into `record_timeline_titles`, which took its ID
     sequence and the input generation that guards publication. Definitions
     of release records moved to their title, one per rules revision.

## Verification

- A rebuild from an empty catalogue, then a single-build edit, publishes
  identical results at all-time, `up_to_date` and an older release. The
  backstop reports no drift.
- Every follow reaches the same title and scope.
- `as_published_at` before and after the migration returns what the old ledger
  and archive returned.
