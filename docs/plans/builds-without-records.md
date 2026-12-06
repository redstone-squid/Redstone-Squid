# Builds stop reading records

## Problem

Records computes from builds, so records depends on builds. Builds also depends on records,
which makes the two one tangle:

- `Build.published_records` holds a `BuildRecords` from `records.domain`, filled by
  `builds/infrastructure/loading.py` through `records.infrastructure.reads.build_titles`.
- `BuildRepository` counts titles for listings (`build_title_counts`) and builds a creator's
  record history for creator stats (`build_titles`).
- `BuildRepository.change_category` and the history snapshot read the timing-variant tables in
  `records.models`. `build-timings.md` removes those.

Every build load pays for a records query whether or not the caller shows titles, and a change
to how records stores titles reaches into builds.

The rest of the original records review is done: the repository and application models were
split by owner and audience, other packages read records through `records.infrastructure.reads`,
and door ranges moved to their own package.

## Design

Builds knows nothing about records. A screen that shows a build with its titles asks records for
the titles of the builds it shows and pairs them, as it already does for other read models.

## Phases

1. **Timings.** `build-timings.md`, which removes the `records.models` import.
2. **Titles off the build.** Remove `Build.published_records`. Its readers (the API build schema,
   catalogue stats and records' own queries) call `build_titles` for the builds they show.
   `BuildLoader.load_many` stops querying records.
3. **Listings and creator stats.** Move title counts out of `BuildRepository`'s listing into the
   catalogue read that composes listings, and creator record history into catalogue stats, its
   only caller. Then add a boundary test that `squid.core.builds` does not import
   `squid.core.records`.

## Risks

Phase 2 changes the API build schema's source of titles, not its shape; the API contract tests
should not change. Pages that list many builds must keep one batched title query per page.
