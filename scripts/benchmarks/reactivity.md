# Reactive graph benchmarks

Run `uv run --locked python -m scripts.benchmarks.reactivity`. For an older revision,
extract its package and run the same benchmark against it. Check the import path on
the first output line.

```sh
snapshot=$(mktemp -d)
git archive d314cdc94 packages/squid-reactivity/src | tar -x -C "$snapshot"
PYTHONPATH="$snapshot/packages/squid-reactivity/src" PYTHONHASHSEED=0 \
  taskset -c 3 .venv/bin/python -m scripts.benchmarks.reactivity
```

These are microseconds per operation on CPython 3.15.0, pinned to one CPU. Each
process took the median of seven warm batches with cyclic GC disabled. The table
shows the median across five processes for the first four revisions and three for
the last revision. Small differences can reflect machine load.

| Operation | Baseline d314cdc94 | Before tracing a6fcbdeb1 | Tracing off d78aa7406 | Shared inputs 6d3e978cb | Evaluation scopes e9afd8431 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cached read | 0.44 | 0.42 | 0.49 | 0.51 | 0.52 |
| Update and read one of 10 | 5.98 | 5.69 | 5.77 | 6.27 | 6.98 |
| Update and read one of 2,000 | 6.04 | 5.79 | 5.64 | 6.34 | 6.99 |
| Read all 2,000 | 836 | 804 | 915 | 970 | 988 |
| Unrelated write then read all 2,000 | 1,344 | 1,359 | 1,489 | 1,792 | 1,771 |
| Unrelated write then read 64-deep chain | 26 | 24 | 41 | 52 | 49 |
| Update 64-deep chain | 148 | 147 | 178 | 210 | 262 |
| Update 64-way diamond | 193 | 203 | 232 | 248 | 307 |
| Resolve diamond subscription addresses | 24 | 24 | 24 | 26 | 23 |
| Switch branch with changed result | 17 | 17 | 19 | 19 | 20 |
| Switch branch with equal result | 14 | 14 | 16 | 15 | 16 |
| Commit 1,000 writes across 1,000 models | 5,058 | 5,109 | 5,216 | 5,009 | 5,097 |

All columns used inactive tracing. Wrapping the benchmark in `trace()` at e9afd8431
raised the cached read to 1.06 µs and the chain update to 411 µs. The next useful
experiment is reducing work on each validation when tracing is off. Updating just
one independent model already costs about the same at both population sizes.

## Discord refresh

The existing `plan72_render_caching._measure_leaf_changes(n, 1, 80)` fixture
refreshes one visible leaf using the test adapter. Other leaves emit no content.
Timing excludes the write and network delivery. The fixture checks that the
unchanged leaves and root never rerender. Median refresh times across three
processes at e9afd8431 were 5.72 ms for 100 components and 47.64 ms for 1,000.
The baseline with the same UI fixture was 6.26 ms and 48.02 ms.

A separate cProfile run of ten 1,000-component refreshes at 6d3e978cb spent
1.28 of 1.37 cumulative seconds in planning. Offer discovery ran 10,020 times.
For this workload, investigate repeated planning before changing reactive subscriptions.
