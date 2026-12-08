# Catalogue page loading

These experiments use the Discord staging harness and the one-build catalogue
fixture from `tests/unit/bot/catalogue/test_build_browse_state.py`. Each sample
opens a fresh catalogue. Baseline and prototype alternate order, with two warmup
samples per variant. Times are local medians with simulated I/O.

## Overlap the first page read with delivery

The build catalogue opts in to preparing its first batch during message
delivery. The existing browse operation publishes the resulting snapshot. Each
open issues one listing query and ends with the build picker available.

| Simulated send / read | First delivery, opt-out → opt-in | Picker ready, opt-out → opt-in |
| --- | ---: | ---: |
| 80 / 50 ms | 85.2 → 85.4 ms | 145.7 → 95.0 ms |
| 20 / 80 ms | 25.4 → 25.2 ms | 116.0 → 95.7 ms |

Ten samples per variant. First delivery measures completion of the initial
destination call. Picker readiness measures entry into the staged UI after the
results edit. Harness setup is included in both numbers.

## Catalogue entry and navigation

Starting the clock at catalogue creation includes the title baseline and grant
lookup. On disposable PostgreSQL with an eligible tag and no configured
baseline, the display-only lookup removed three SQL statements. The shared
catalogue went from eight to five statements before first delivery, the personal
catalogue from nine to six. Median entry-to-delivery times were 17.1 → 11.7 ms
and 14.7 → 12.5 ms respectively (10 alternating samples, other bot services
using fixtures).

For a Next click between two 15-build pages, an 80 ms simulated pending edit
and a 50 ms page read took 155.9 ms sequentially and 102.9 ms with overlap
(eight samples per variant). Each click made one page query and two writes.

## Construct the detail child on selection

With zero added I/O, selecting build 7 took 4.91 ms with the atomic detail
factory and 4.28 ms with a child retained by the selection action (40 samples
per variant). Runtime tree passes fell from four to three. Both paths delivered
the build detail.

Constructing the child in a synchronous computed during render raises
`LayoutInvariantError`. The action prototype respects component ownership,
but covers only direct selection. A general replacement would also need to
preserve the child on same-item refresh and handle initial focus, focus
restoration and stepping across source batches.

## Slash command to usable results

Run `python -m scripts.benchmarks.catalogue_commands` against a populated
catalogue. The benchmark sets PostgreSQL connections to read-only. Use
`--host 127.0.0.1 --port 5432` for the local Compose database from the host.

On a catalogue with 9,654 builds, each sample invoked the decorated command as
an unlinked guild user. Timing starts at callback entry and ends when the
in-memory Discord transport receives an enabled result picker with options.
Gateway transit, discord.py's command tree checks and Discord HTTP are outside
the measurement. Cold opens use fresh bot caches, services and connection
pools. Warm opens repeat the same command immediately. Both share PostgreSQL
buffers. One warmup pair per command was discarded, then eight pairs per
command were measured in alternating command order.

| Command | App cache | Acknowledgement after | Usable results, before → after |
| --- | --- | ---: | ---: |
| `/records` | Cold | 58 ms | 1,019 → 467 ms |
| `/records` | Warm | 13 ms | 876 → 373 ms |
| `/search 5x5` | Cold | 19 ms | 628 → 368 ms |
| `/search 5x5` | Warm | 0.2 ms | 895 → 240 ms |

Each column is a median. Acknowledgement is the initial loading message for
records and a defer for search. Repeating each command 12 times on one
long-lived client gave 892 → 402 ms for records and 523 → 240 ms for search.
Use the long-lived comparison for steady state. Python GC took 452 ms in the
original paired warm search sample and 35 ms in the original long-lived one.

The records listing now pages title and outcome IDs before hydrating standings.
Name-based sorts resolve the latest wording for eligible titles in bulk. The
original plan made 60,928 latest-definition probes across 30,463 standings.
The resulting pages and links matched for all four sorts across first, next,
backward and offset pages in both all-time and Java up-to-date scopes.

The grouped build search previously hydrated 168 related records for 15 build
hits. The bot requests two previews per build and a remaining count. Opening
the records control fetches the complete group if needed. The REST API still
returns every related record. Both consumers read fewer columns for results
and match evidence after ranking.

Alternating the old and new full search service on the same database for
`5x5` with `group_by_build=true` and 20 hits gave 585 → 341 ms in build
scope and 2,295 → 1,123 ms across all scopes (four samples after warmup).
Full results compared equal. These service timings exclude HTTP serialization
and the REST handler’s additional build hydration.
