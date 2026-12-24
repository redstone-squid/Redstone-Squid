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

When several layouts are equally good, the planner keeps the forms the reader
already sees. A better layout always wins, so a section that was shortened
returns to its full form as soon as that fits. Spreads don't remember forms.

When a V2 text stack overflows, the planner can combine independent
presentation choices one subtree at a time. At each step it keeps the best
choice for each character count, component count, and set of fidelity losses.
The search report records the number of surviving layouts in `text_flow_widths`.

When one region needs pages and no page size is known in advance, the planner
extends each page until the target rejects it. It then tries every smaller page
count, so the result uses the fewest pages and fills the early ones first.
With several regions, it works out how much room each needs for every page
count, then divides the message to minimise their total page turns.

The search stops once a layout with every first choice fits. Certification checks
the chosen layout against target limits. A page family
covers every reachable combination of region pages, so a page turn can select
a certified view without searching again. When a target says its regions add
up, as Discord V2 does, the planner checks each page once, adds the regions'
worst costs, and builds each view when a reader asks for it. Shared assets,
custom footers and budgets around several regions need every combination
checked. A current-view result certifies only the selected pages and can replan
on navigation. A valid result can still report `optimal=False` if the search ran
out of work.

To ask why a screen looks the way it does, print `explain(document, request)`, or
`staged.explain()` inside a `testing.stage` block. If the document doesn't fit one
message, it names parts that can't be shown together, dropping any the conflict doesn't
need, and the limit they exceed. Otherwise it lists each part that missed its preferred form, and what that
form would break or cost. It plans many variations, so keep it out of handlers. Run
`just ui-gallery tests/unit/bot --ui-gallery-explain` to explain every bot screen.

For the raw result, read `MessageSpread.anchors` for the start of each continuation.
Each message's `PlanReport` gives the chosen offer keys and region page ends. Pass region
identities from the report to `PlanResult.for_page()` to select another view, and check
`PlanResult.certificate` for the scope of the fit checks.

## Restyle content you didn't build

A rule pairs a selector with a change, and `ui.styled` applies rules to the
children passed with it. Rules run after components expand, so they reach
nodes that a widget built. For example, each card here may collapse into one paragraph:

```python
from squid_ui.authoring.semantic import Section
from squid_ui.selectors import select


@ui.offer(select(Section).where(is_card))
def compact(card: Section) -> ui.Offered:
    return ui.offered(ui.paragraph(summary(card)), fidelity=ui.presentations.equivalent())


ui.styled(compact, *cards)
```

`ui.offer` adds a form that the planner uses only when the original doesn't
fit. The other rules always apply:

- `ui.show(selector)` replaces each match. The replacement must keep the
  match's controls and pagers.
- `ui.show_text(r"\bcat\b", "strong")` styles matching words, except in code,
  links and mentions.
- `ui.defaults(List, page_size=5)` fills in arguments the author left out.
  It supports `page_size` for lists and paginated regions, and `display` for tables.

When scopes nest, inner rules apply first. Rules don't reach content that
`ui.context` generates. `PlanReport.rules` lists every match, and
`selected_rules` names the rule behind each form the planner chose.

## Which controls are live?

The adopted plan holds the current bindings and the component tree they came
from. Discord publication also records the last confirmed view and control IDs
for each message. An identical redraw can adopt new bindings while keeping the
same IDs. In a spread, a message that missed a required edit keeps its previous
view and needs repair, while other messages can already show the adopted plan.

A press is checked against the message it came from. For exclusive actions, a
press on a message that needs repair refreshes it before the reader tries again.

## Share state between components { #reusable-reactive-models }

Use `ui.state()` for local state. Pass a model directly when two components
already know each other. When several descendants need the same model,
install its class once on their common ancestor.

```python
import squid_ui as ui


class CounterModel(ui.Reactive):
    count: int = ui.state(0)


class AddButton(ui.Component):
    async def increment(self, event: ui.PressEvent) -> None:
        event.use(CounterModel).count += 1

    def render(self) -> ui.LayoutNode:
        return ui.action_row(ui.action("Add", self.increment, key="add"))


class Panel(ui.Component):
    def __init__(self) -> None:
        self.install(CounterModel)
        self.button = AddButton()

    def render(self) -> ui.LayoutNode:
        return ui.stack(ui.paragraph(str(ui.use(CounterModel).count)), self.button)
```

Each panel owns its counter. The panel reads it with `ui.use(CounterModel)`
during render. The handler uses `event.use(CounterModel)` to update the
counter for the button that was pressed. The same button instance can appear
under two panels with different counters.

A missing plugin raises `LookupError`. While the handler runs, `event.use`
keeps the same binding across an `await`. Use `event.reveal(ref)` to navigate
from the same placement once the action commits.

Call `install` once during setup with all the classes or zero-argument
functions for that owner. A factory can read another installed value with
`ui.use` in any declaration order. Use the same callable for installation
and lookup. For example, `self.install(CounterModel, summary)` can include a
function `summary` that builds a model from `ui.use(CounterModel)`. Read the
result with `ui.use(summary)`. Calling `summary()` would build another model.

If a factory returns a `ui.ManagedService`, its work starts after the owner
mounts. Use `self.own(service)` for private activity. Construction order
doesn't guarantee that another service has finished starting.

To share an existing value for one render, declare a key such as
`title = ui.ContextKey[str]("title")` once. The parent calls
`ui.provide(title, self.title)` during render. Descendants read
`ui.use(title)` or `ui.use(title, default="Untitled")`. This passes access
without taking ownership. Inline components can read context but cannot
provide it. Read context in `render()` so later actions capture the correct
placement.

## Collect contributions from several features

An extension point lets a screen decide where to display information while
each feature decides what to supply. Declare the point once and give it the
type of one contribution.

```python
from collections.abc import Callable

hints = ui.ExtensionPoint[Callable[[], str]]("hints")


class CountHint:
    def __init__(self) -> None:
        self.model = ui.use(CounterModel)
        ui.contribute(hints, self.message)

    def message(self) -> str:
        return f"The count is {self.model.count}."


class Hints(ui.Component):
    def __init__(self) -> None:
        self.contribute(hints, lambda: "Press Add to count.")
        self.install(CountHint, CounterModel)
        self.button = AddButton()

    def render(self) -> ui.LayoutNode:
        return ui.stack(*(ui.note(hint()) for hint in ui.use(hints)), self.button)
```

The callbacks run on each render, so the count stays current. `ui.use(hints)`
returns a tuple in declaration order from the root down to this placement.
An empty point returns `()`. A handler can read the same contributions with
`event.use(hints)`. Register contributions during setup. A plugin factory
can add to a point. Reading it has to wait until setup finishes.

## Choose who can see and use a screen

A screen's `ResponseSpec` controls opening behavior. `audience` governs who can
see the message. `access` governs who can drive it, which only matters once others
can see it. For example, a shared counter needs both a public message and access
for everyone who can see it.

```python
class SharedCounter(Counter):
    policy = ResponseSpec(audience="public", access=Everyone())
```

Access says whose conversation a message is. It does not decide what anyone is
allowed to do: the services behind your handlers check that on every action.

- **Opener only**, the default. Everyone else is an outsider. They are told the
  controls belong to someone else, unless the screen overrides `answer_outsider`
  to send them a screen of their own, such as a catalogue opened where they pressed.
- **`Everyone()`.** Anyone who sees it can press. Handlers that need a
  permission check it themselves, so a refusal can name the action.
- **Your own `AccessPolicy`**, for owners worked out at press time, such as a
  draft's editors. Ask your permission service and return `Allowed`, `Outsider`,
  or `Denied(reason)`. `Denied` refuses without offering a copy.

Use the [standalone rendering guide](squid-ui-slack-quickstart.md) if your
application already handles delivery and needs to produce output for another target.
