# Builds stop reading records

Status: implemented. `tests/architecture/test_boundaries.py` checks that `squid.core.builds`
does not import `squid.core.records`.

## Problem

Records computes from builds, so records depends on builds. Builds also read records: every
build load queried its titles into `Build.published_records`, `BuildRepository` counted titles
for listings and built creators' record history, and category changes locked the
timing-variant tables in `records.models`. Every build load paid for a records query whether
or not the caller showed titles.

## Design

Builds knows nothing about records. A reader that shows a build with its titles asks records
for them and pairs them:

- `RecordQueryRepository.build_titles` and `build_title_counts` read titles for a batch of
  builds. Only approved builds show titles, so a build withdrawn after holding one shows none.
- `BuildQueryService` fills `PublicBuildSummary.record_summary` through the `BuildTitleCounts`
  port its unit of work provides, with one batched query per page.
- `BuildDetail.from_domain` takes the titles, which the API reads through
  `PublicRecordQueryService.build_titles`.
- `CatalogueStatsService.creator_stats` composes `BuildRepository.creator_builds` with the
  titles of those builds.
- [Build timings](../build-timings.md) moved timings onto the build and dropped the variant
  tables.
