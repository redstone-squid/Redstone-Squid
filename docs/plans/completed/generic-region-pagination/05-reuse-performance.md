# Page turn measurements

Run `uv run --locked python scripts/benchmarks/region_pagination.py` from
the repository root. The [benchmark](../../../../scripts/benchmarks/region_pagination.py)
plans each document from scratch, tries cached page breaks, then averages
50 turns through a certified page family.

One run on Python 3.14 gave the following results. Warmup affects the timings.
Use the work counts to compare the searches.

| Workload | Cold ms | Hinted ms | Turn ms | Cold operations | Hinted operations | Completion |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 100 items, ten mandatory pages | 34.90 | 11.37 | 1.93 | 16,010 | 16,236 | Complete |
| Nested regions | 6.20 | 5.09 | 0.72 | 2,346 | 2,411 | Complete |
| Component and text limits | 625.86 | 596.16 | 0.36 | 200,000 | 200,000 | Exhausted with certificate |
| Long text | 141.85 | 136.26 | 0.17 | 199,995 | 200,000 | Exhausted with certificate |

Hints cost a little work to check. The constrained cases reached their
allowance with a valid layout and no proof of optimality. Every turn
through a certified family used zero search operations and zero target
evaluations. Selecting a page, resolving anchors and preparing bindings
still take time.

`result.metrics` counts work in the current call. `result.report.search`
keeps the original search outcome even on a retained turn. See
[planning caches](../squid-ui-caching.md) for what can be reused.
