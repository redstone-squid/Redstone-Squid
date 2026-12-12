# How a screen updates

In the [Discord quickstart](squid-ui-quickstart.md), a counter holds an integer,
describes a message, and handles button presses. Those three pieces are enough
to explain what Squid UI does when the count changes.

## From state to message { #end-to-end-flow }

1. **Render the component.** The runtime calls `render()`. The counter reads its
   count and returns nodes describing a heading, a paragraph, and an action.
   Keep this method focused on describing the interface. Put writes and network
   requests in handlers or application services.
2. **Plan the layout.** The planner arranges those nodes for a *target*, which
   describes what the platform supports and what limits apply. The result
   contains a *scene* describing what to display and *bindings* that connect
   controls to Python handlers.
3. **Draw and deliver.** The Discord renderer turns the scene into a message
   payload. The adapter sends or edits messages, then applies the delivery
   outcome and adopts the plan's bindings and presentation updates.

When Discord reports an **Add** press, the runtime uses the current binding
to call the handler. Updating state read by `render()` makes the screen stale,
so the runtime can repeat the cycle. Use stable keys for controls that are
rendered repeatedly so the runtime can track their identity.

Frontend adapters call `ComponentRuntime.prepare()` to get a render candidate.
They plan from its tree, then commit the candidate after delivery or discard it
when the update is abandoned. The candidate holds the render's subscriptions
and revision, so changes during delivery stay pending. Commit returns lifecycle
hook errors so the adapter can activate the delivered controls before reporting
them. Use `render_component_tree()` to inspect a tree outside the delivery cycle.

## How the planner fits a document

When a Discord screen permits multiple messages, `plan_spread()` tries the
previous message cuts, the whole document, then new cuts. It tries to fit
everything without shortening or omission before allowing those changes.

For each proposed message, `search_composition()` explores representations and
page breaks together. A compact representation can free room for another
region. A paginated region shows one page at a time, while continuation messages
can all be visible together.

When a V2 text stack overflows, the planner can combine independent
presentation choices one subtree at a time. At each step it keeps the best
choice for each character count, component count, and set of fidelity losses.
The search report records the number of surviving layouts in `text_flow_widths`.

Certification checks the chosen layout against target limits. A page family
covers every reachable combination of region pages, so a page turn can select
a certified view without searching again. For independent Discord V2 text
regions, the planner checks each page once, adds the regions' worst costs,
and assembles the requested view from those checked pages. A current-view
result certifies only the selected pages and can replan on navigation. A
valid result can still report `optimal=False` if the search ran out of work.

To trace a result, read `MessageSpread.anchors` for the start of each continuation.
Each message's `PlanReport` gives the chosen offer keys, region page ends, and
violations encountered across the search. Pass region identities from the report
to `PlanResult.for_page()` to select another view. Check `PlanResult.certificate` for the
scope of the fit checks. For example, Search Help's `reference` chooses between
`fields` and `compact`. A component-budget violation records a failed candidate
in that search. The report does not associate every violation with one offer.

## Which controls are live?

The adopted plan holds the current bindings and the component tree they came
from. Discord publication also records the last confirmed view and control IDs
for each message. An identical redraw can adopt new bindings while keeping the
same IDs. In a spread, a message that missed a required edit keeps its previous
view and needs repair, while other messages can already show the adopted plan.

A press is checked against the message it came from. For exclusive actions, a
press on a message that needs repair refreshes it before the reader tries again.

## Share state between components { #reusable-reactive-models }

Use `sl.state()` on a component for values that belong to that instance.
When multiple components need to read or change the same values, put them on
an `sl.Reactive` model and give the components the same model instance. Reads
from the model during `render()` are tracked in the same way as reads from the
component.

## Choose who can see and use a screen

A screen's `ResponseSpec` controls opening behavior. `audience` governs who can
see the message. `access` governs who can interact with it. For example, a shared
counter needs both a public message and access for everyone who can see it.

```python
class SharedCounter(Counter):
    policy = sd.ResponseSpec(audience="public", access=sd.Everyone())
```

Use the [standalone rendering guide](squid-ui-slack-quickstart.md) if your
application already handles delivery and needs to produce output for another target.
