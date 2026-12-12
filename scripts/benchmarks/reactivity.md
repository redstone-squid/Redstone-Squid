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

## Computed validation

Times are microseconds per operation on CPython 3.15.0 with tracing off. Each
process took the median of seven warm batches with cyclic GC disabled. Before
and after runs alternated on one CPU, with five processes per revision. The
original column comes from the earlier five-process run for context.

| Operation | Original d314cdc94 | Before e0ae780c4 | After c1a310ba0 |
| --- | ---: | ---: | ---: |
| Cached read | 0.44 | 0.48 | 0.41 |
| Update and read one of 10 | 5.98 | 5.52 | 5.20 |
| Update and read one of 2,000 | 6.04 | 5.38 | 5.16 |
| Read all 2,000 | 836 | 926 | 766 |
| Unrelated write then read all 2,000 | 1,344 | 1,563 | 1,379 |
| Unrelated write then read 64-deep chain | 26 | 43 | 26 |
| Update 64-deep chain | 148 | 154 | 121 |
| Unrelated write then read 64-way diamond | 36 | 48 | 40 |
| Update 64-way diamond | 193 | 191 | 166 |
| Resolve diamond subscription addresses | 24 | 23 | 23 |
| Switch branch with changed result | 17 | 17 | 16 |
| Switch branch with equal result | 14 | 14 | 13 |
| Commit 1,000 writes across 1,000 models | 5,058 | 4,927 | 4,894 |

The earlier evaluation scope changes at e9afd8431 took chain updates to 262 µs.
By e0ae780c4, reusing collectors and avoiding temporary scopes had already
recovered most of that cost. Validating settled inputs in place and simplifying
cycle checks brought chain updates down another 21%. An unrelated write still
forces the next full scan to check input versions. Small differences can reflect
machine load.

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
