# Who keeps the page?

Use [`sl.paginated`](../../../packages/squid-ui/src/squid_ui/factories/containers.py)
when the planner has all the items. It fits as many as it can up to
`page_size`, leaving room for the header, footer and navigation. The
application still owns database queries and the selection rules for a
picker.

| Arguments | Who remembers the position |
| --- | --- |
| `page=0` or another initial index | The runtime keeps a cursor after the first delivery. |
| `page=InitialPage(anchor=...)` | The runtime starts at the named item if present, then remembers the reader’s turns. |
| `page=value, on_change=handler` | The application stores the new value when the handler receives a page request. |
| `page=RoutedPage(value, route)` | The host encodes destinations in persistent route IDs and redraws after dispatch. |

Indexes start at zero. Negative indexes count from the end. The planner
clamps the requested page after it knows the number of pages.

## What happens when items move?

Give each item a stable key. The [cursor coordinator](../../../packages/squid-ui/src/squid_ui/planning/pagination/cursors.py)
follows that key across page breaks. If the item disappears, it picks the
nearest survivor in the **last displayed order**, favouring the next item
on ties. With `a, b, c, d` and anchor `c`, deleting `c` selects `d` even
if the remaining list was reordered. Changed content with no surviving
anchor starts at page zero.

A nested pager keeps its position while hidden. A successful removal
discards it. Planning only stages cursor updates. Apply `session_updates`
when delivery succeeds so a failed edit preserves the reader’s original
position. Committing an older edit also leaves a newer pending turn intact.
The [anchor cases](../../../packages/squid-ui/tests/test_anchor_recovery.py)
illustrate both rules.

## Persistent navigation

[`RoutedPage`](../../../packages/squid-ui/src/squid_ui/pages.py) calls
`route(target)` for each destination. `seek_route()` supplies an input route
for a jump menu. `jump_route(page, pages)` encodes a button for opening a
jump form. These functions can run repeatedly for layouts the planner
discards. Encode IDs without registering handlers. The host checks access
and validates the submitted page against current data.

## Picking across pages

[`OptionWindow`](../../../packages/squid-ui-widgets/src/squid_ui_widgets/_option_window.py)
filters unavailable choices before splitting them into pages. It records
the rendered page, ordered available keys and window size. A delayed
submission still applies to that page after a turn. Membership, order or
window-size changes invalidate it. Label edits alone are safe. The host
must separately check authorization and any revision of shared state.

[`MultiChoice`](../../../packages/squid-ui-widgets/src/squid_ui_widgets/multi_choice.py)
replaces picks on the submitted page. With `a` selected on page one and
`b` on page two, picking `c` on page two gives `a, c`. Clearing page two
leaves `a`. A nonempty pick clears exclusive rival groups, so those groups
also release their slots when calculating menu capacity. The small-panel
modal replaces the whole selection. Invalid staged picks stay available
for correction until a valid commit.
