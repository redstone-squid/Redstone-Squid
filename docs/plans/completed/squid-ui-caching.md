# When Squid UI can reuse a plan

For a slow redraw, start with `result.metrics.reuse`. A page turn through
a certified family should require zero new target evaluations. Editing an
item can require a new search even if most of the document is unchanged.

| `PlanReuse` | What the planner reused |
| --- | --- |
| `EXACT` | The same owner’s live result. The source object, environment, presentation session and revision all match. |
| `ALLOCATION` | A certified layout. Page coordinates or ordinary action callbacks may have changed. |
| `MISS` | A fresh plan. If `partition_hint` is set, the planner tried prior page breaks against the current content, limits and bindings. |

[`ExactPlanCache`](../../../packages/squid-ui/src/squid_ui/planning/caches.py)
keeps the pending and committed results separate. A failed delivery can
reuse the pending computation on retry. Only a matching result accepted
after its session updates becomes the committed generation. A hit cannot
establish which continuation messages reached Discord. See
[how a screen updates](../../public/squid-ui-architecture.md).

## What invalidates reuse?

- Changing the target, localization, palette, reservations or navigation
  version changes the planning environment. `ExactPlanCache.statistics()`
  reports misses by source, environment, presentation or disabled reuse.
- [Retained layouts](../../../packages/squid-ui/src/squid_ui/planning/composition_state.py)
  can replace ordinary action callbacks when every changed callback has
  a slot. [Binding a new generation](../../../packages/squid-ui/src/squid_ui/planning/action_projection.py)
  starts an empty cache of bound pages. Changes to labels, availability
  or structure can require certification again.
- Route factories can encode new external state behind the same callable.
  Routed pages, live native nodes and contextual inputs bypass replay,
  retained layouts and page-break hints.
- `PartitionHintCache` keeps only proposed cuts. A hint cannot authorize
  a handler, replay a route or exclude another legal break.

[Fingerprinting](../../../packages/squid-ui/src/squid_ui/planning/identity.py)
keeps immutable subtrees with their digests so object ID reuse cannot
produce a hit. It skips mutable parents but can reuse immutable children.
The default bounds are 4,096 entries and 4 MiB for fingerprints, 32 entries
and 1 MiB for bound pages. These estimates exclude application objects
behind handlers and can count shared subtrees more than once.

## Measuring a change

Compare `snapshot=ExactPlanCache(reuse=False)` with a regular cache.
Both stage the result and commit after delivery. The disabled cache
skips exact replay, retained layouts, hints and stored fingerprints.

Run `uv run --locked python scripts/benchmarks/ui_planning_cache.py`.
One [benchmark](../../../scripts/benchmarks/ui_planning_cache.py) run used
12 paragraphs, two fixed pages and an action. Times are medians over
60 updates and cover planning alone.

| Scenario | Cold ms | Reuse enabled ms | Target evaluations, cold / reuse |
| --- | ---: | ---: | ---: |
| Cold start | 2.819 | 2.666 | 120 / 120 |
| Exact input | 2.978 | 0.010 | 120 / 0 |
| New callbacks | 3.346 | 0.759 | 120 / 0 |
| Page turn | 3.111 | 0.285 | 120 / 0 |
| One leaf edited | 2.967 | 2.583 | 120 / 120 |

Fingerprint accounting stayed below 190 KiB in these scenarios. See the
[page turn measurements](generic-region-pagination/05-reuse-performance.md)
for nested regions and competing resource limits.
