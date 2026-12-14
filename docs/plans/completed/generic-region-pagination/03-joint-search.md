# How the planner chooses a layout

[`plan(document, target=target)`](../../../../packages/squid-ui/src/squid_ui/planning/planner.py)
searches representations and page breaks together. A more compact table, for
example, can leave room for a neighbouring pager. To reproduce a choice, use
`CompositionOptions(automatic=True)` and supply `selections` or `partitions`
keyed by `OccurrenceId`. Page ends are exclusive. Omitting `automatic=True`
from an explicit `CompositionOptions` requests fixed choices.

## What fits

The planner keeps a source item’s identity separate from its position on
the page. A table can break between rows and repeat its headings. A long
paragraph can continue onto another page under the same source key.
Unbreakable groups stay together, and a keep-with-next rule removes the
break after its item. Every page of a nonempty region needs a complete
legal unit.

Each candidate pays for its repeated headings, footers, controls and
navigation. Limits apply within each enclosing budget. A hard minimum
reserves unused capacity, including when a region has a short last page.
Nested reservations count overlapping space once. A budget grants no
permission to omit or shorten content.

A [page family](../../../../packages/squid-ui/src/squid_ui/planning/certification.py)
must fit every reachable combination of visible pages. A nested region
counts only on parent pages that contain it. Attachments shared on the
same page count once. Equal standalone costs are insufficient grounds to
discard one choice, as the [attachment example](README.md) shows.

## Which fit wins

[Allocation policy](../../../../packages/squid-ui/src/squid_ui/planning/allocation_policy.py)
compares admissible candidates in this order.

1. Minimize unmet soft goals. Compare each resource in its own units.
2. Compare presentation preferences. Lower ranks win and gaps between
   numbers have no effect. Compare the worst choice first among siblings
   of equal priority, so two second choices beat a first and a third.
   A higher `RegionPolicy.priority` takes precedence.
3. Prefer a strict subset of the same losses. Omitting one field and
   shortening an unrelated paragraph remain incomparable.
4. For equivalent losses, minimize missed `min_fill` and `widows` goals,
   then page turns. Count each region’s turns once across combinations.

The [search](../../../../packages/squid-ui/src/squid_ui/planning/search/coordinator.py)
tries promising cuts early. Splitting a feasible page again can only add
turns once its soft goals are met and its presentation is fixed. Other
legal cuts remain eligible. The [small search cases](../../../../packages/squid-ui/tests/test_composition_search.py)
compare results with exhaustive enumeration.

## Diagnose a result

Read `result.report.selected_offers` and `result.report.regions` for the
winning choices. `result.report.search.violations` includes rejected
candidates across the search. Check `completion` and `optimal` before
concluding that the planner examined every relevant alternative.

| Outcome | Meaning |
| --- | --- |
| Complete | The winner is optimal among the supported offers and legal cuts. |
| Exhausted or unsupported with a result | The returned layout fits. A better layout may exist. |
| `CompositionSearchExhaustedError` | The planner ran out of work before it found a valid layout. |
| `CompositionUnsupportedError` | The target lacks a required capability. Inspect `diagnostics.unsupported`. |
| `CompositionInfeasibleError` | The supported choices cannot fit. Check the resource limits and reservations. |
| `CompositionRejectedError` | One explicit selection failed. Other choices may fit. |

The work allowance counts operations through certification, including
target work. Custom rules charge `context.work` for their own operations.
A mismatch between declared and constructed output is an invariant error.
The [budget tests](../../../../packages/squid-ui/tests/test_composition_search_budget.py)
cover interruptions at different stages.
