# Catalogue page loading

These experiments use the Discord staging harness and the one-build catalogue
fixture from `tests/unit/bot/catalogue/test_build_browse_state.py`. Each sample
opens a fresh catalogue. Baseline and prototype alternate order, with two warmup
samples per variant. Times are local medians with simulated I/O.

## Overlap the first page read with delivery

The prototype starts `BrowseSession._resolve` when the loading message enters
its destination. It retains the resulting snapshot for the existing browse
operation to publish after delivery. Each open issues one listing query and
ends with the build picker available.

| Simulated send / read | First delivery, baseline → overlap | Picker ready, baseline → overlap |
| --- | ---: | ---: |
| 80 / 50 ms | 84.6 → 84.9 ms | 144.6 → 93.6 ms |
| 20 / 80 ms | 25.0 → 24.9 ms | 114.9 → 95.1 ms |

Ten samples per variant. First delivery measures completion of the initial
destination call. Picker readiness measures entry into the staged UI after the
results edit. Harness setup is included in both numbers.

The latency saved tracks the shorter wait. A production version needs an
opt-in preparatory read whose lifetime belongs to the send attempt. It must
cancel on abandoned delivery and let the normal operation handle read failures,
revision checks and publication. The prototype exercised successful sends.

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
