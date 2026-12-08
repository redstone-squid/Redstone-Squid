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

| Command | App cache | Acknowledgement | Usable results | SQL execution | Python GC |
| --- | --- | ---: | ---: | ---: | ---: |
| `/records` | Cold | 59 ms | 1,019 ms | 923 ms | 7 ms |
| `/records` | Warm | 15 ms | 876 ms | 805 ms | 8 ms |
| `/search 5x5` | Cold | 20 ms | 628 ms | 303 ms | 44 ms |
| `/search 5x5` | Warm | 0.2 ms | 895 ms | 221 ms | 452 ms |

Each column is a median. Acknowledgement is the initial loading message for
records and a defer for search. SQL measures cursor execution through result
buffering. GC measures wall time inside Python collections and can overlap SQL.

Repeating each command 12 more times on one long-lived client per command
gave warm medians of 892 ms for records and 523 ms for search. Search GC fell
to 35 ms with this sampling pattern. The paired search result is sensitive to
collection timing, so use the long-lived sample for steady-state comparisons.

For records, the warm page-selection query alone took 748 ms. Its PostgreSQL
plan processed 30,463 current standings and executed the latest-definition
subquery 60,928 times before returning 16 rows (15 plus the pagination
lookahead). The first candidate is to make the effective listing order cheap
to retrieve and load the full standing only for the selected IDs.

For search, service instrumentation counted 168 related records for the 15
builds on this page. The grouped result description shows at most two records
per build and a count. A candidate is to load those previews and counts for
the list and fetch the remaining records and their match evidence when the
user opens the group.
