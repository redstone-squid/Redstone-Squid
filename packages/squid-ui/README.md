# squid-ui

`squid-ui` builds interfaces from application state. Components describe content and
controls in a Document. The planner chooses a layout that fits a frontend's limits
and records it in an immutable Scene. A renderer constructs the frontend output
without making new layout decisions.

See [how rendering and planning work](https://redstone-squid.github.io/Redstone-Squid/squid-ui-architecture/#end-to-end-flow)
for the complete cycle, compilation, pagination, and caching.

This is an alpha release. The scene protocol is versioned, but the Python API may change before
1.0.

```python
import squid_ui as ui


class Counter(ui.Component):
    count: int = ui.state(0)

    def render(self) -> ui.LayoutNode:
        return ui.section(
            ui.paragraph(str(self.count)),
            ui.action_row(ui.action("Add", self.add)),
            title="Counter",
        )

    async def add(self, event: ui.PressEvent) -> None:
        self.count += 1
```

For reusable state and behavior without rendering, extend `ui.Reactive`. `Component` already
extends it. A model can contain state, computed properties, resources, operations, and other models.
Pass the same instance to components that should share it; the runtime automatically follows the
fields each render reads. Models need no bus, scope, or `super().__init__()` call. See
[reusable reactive models](https://redstone-squid.github.io/Redstone-Squid/squid-ui-architecture/#reusable-reactive-models).

The base package contains semantic nodes, shared planning, the component runtime, and
the scene envelope. Native primitives, scene vocabularies, codecs, and renderers belong to
`squid-ui-discord`, `squid-ui-slack`, and `squid-ui-html`. The core has no dependency
on those packages or their SDKs.

Install `squid-ui-html` to plan a portable document as native HTML:

```python
import squid_ui as ui
import squid_ui.ext.html

document = ui.section(
    ui.paragraph(ui.md("**Compact**, semantic, and accessible.")),
    title="Build details",
)
planned = ui.planning.plan(document, target=squid_ui.ext.html.target())
fragment = squid_ui.ext.html.Renderer().draw(planned.scene, plan=planned)
```

`Renderer(standalone=True)` adds the document shell and neutral responsive CSS. It accepts only
HTML scenes; `squid_ui.ext.discord.preview.DiscordPreviewRenderer` is available when a tool specifically needs to inspect
a planned Discord Components V2 scene in a browser.

[Build the wheels](https://redstone-squid.github.io/Redstone-Squid/squid-ui/#install-from-source),
then install the core to write a renderer or portable component library.

```console
python -m pip install --find-links dist squid-ui==0.1.0a1
```

For component-owned subscriptions and background work, install `squid-ui[services]`.
Use `self.own(service)` for a private `ManagedService` or `self.install(ServiceClass)` to
share it with descendants. Read the service with `ui.use(ServiceClass)` during render
or `event.use(ServiceClass)` in the control's handler. A supervised `UIExecutionHost`
runs `run()` on committed mount and awaits cleanup on unmount.
Ordinary state and rendering do not require this optional AnyIO backend. The Discord package
includes and integrates it automatically.

Most Discord applications should install `squid-ui-discord`, which brings this package with it
and provides owner-scoped `Scope`, `Request`, and `Screen` entry points.
Applications compiling Block Kit should install `squid-ui-slack`, which adds Slack SDK drawing
without a listener or delivery runtime.

- [Suite overview](https://redstone-squid.github.io/Redstone-Squid/squid-ui/)
- [Quickstart](https://redstone-squid.github.io/Redstone-Squid/squid-ui-quickstart/)
- [How a screen updates](https://redstone-squid.github.io/Redstone-Squid/squid-ui-architecture/)
- [Scene protocol 1 schema](https://redstone-squid.github.io/Redstone-Squid/schema/scene-v1.schema.json)

## Render factories

Import `squid_ui as ui` and use the factories directly in `render()`.

| What you want to describe | Factories |
| --- | --- |
| A heading, a paragraph, or a note | `heading`, `paragraph`, `note` |
| Children read from top to bottom | `stack` |
| Related content with an optional title | `section` |
| Repeated or structured content | `items`, `fields`, `table`, `media` |
| Actions side by side | `action_row` with `action`, `link`, or other controls |
| Selection from authored options or frontend-resolved entities | `choices` with `choice`, or `entity_picker` with optional `entity_choice` fallback options |

Use `actions(..., overflow="wrap")` for several rows or `overflow="menu"` to
allow eligible commands to fold into a menu. Use `paginated()` for a region
with its own Previous and Next controls.

## Passing interactions to components

Use `ui.command` when a component should place a control and the caller
should decide when it can run. Accept `ui.CommandLike[EventT]` to also
allow a plain callback. Forward the value intact to the control factory.
For a handler shared across controls, use `ui.ActionEvent[ContextT]` to
preserve the frontend context type.

```python
def toolbar[ContextT](save: ui.CommandLike[ui.PressEvent[ContextT]]):
    return ui.action_row(ui.action("Save draft", save))


def render(self):
    return toolbar(ui.command(self.save, guard=ui.guards.once(), busy=ui.interactions.BusySpec()))
```

On Discord, guards check the incoming press or selection before the handler
receives its typed event. Use `ui.guards.when(predicate, reason=...)` to
explain a denial. One choice set shares a guard ledger. Changing the binding
expires its pending confirmation.

Pass `record=ui.Recording(self.history, "Rename")` to `ui.command` to record an edit.
`ui.action` and `ui.form_trigger` also accept a bare history to use the control's label.
`ui.history_actions(self.history)` propagates reversal errors. To handle
them in the UI, pass `ui.HistoryControls(self.history, on_result=report)`
instead. See [undo and redo](https://github.com/redstone-squid/Redstone-Squid/blob/master/docs/plans/squid-ui-history.md).

Put dispatch options on the command when using one. A `form_trigger` takes
a submit command via `on_submit`. Its mode applies to the form, overriding
the spec's mode. Keep the opening guard on the trigger. Submit commands
cannot declare a guard or busy indicator.

## Component lifetime

For shared layout, construct a `StatelessComponent` directly in `render()`, for example
`ui.stack(Greeting(self.name), self.editor)`. It shares the parent's control keys and can
read reactive values and shared context. Keep state, resources and lifecycle hooks on the parent.

```python
@dataclass(frozen=True)
class Greeting(ui.StatelessComponent):
    name: str

    def render(self) -> ui.LayoutNode:
        return ui.paragraph(f"Hello, {self.name}!")
```

Inline layout renders with its parent. Returning a `StatelessComponent` from `@ui.computed`
caches the instance and still calls its `render()`. Use a computed property on the parent
for expensive derivations from reactive inputs.

Declare a key once, for example `title = ui.ContextKey[str]("title")`. During render,
a component can share a value with `ui.provide(title, self.title)`. Descendants read
`ui.use(title)` or `ui.use(title, default="Untitled")`. Read it in `render()` so each
placement captures the right value for its actions. Inline components can only read.

Keep translated `Text` unresolved in computed values so the planner can apply the current
language. A standalone `ComponentRuntime` captures the locale at creation. Use
`runtime.set_context(ui.chrome.localization, localization)` to change it, or
`root.localize(localization)` for a Discord message.

Annotate what a component takes, as in a dataclass. A field with `ui.state` belongs to the component
instead. `setup()` runs once with the arguments in place, to build children and sources:

```python
class Row(ui.Component):
    build: Build
    open: bool = ui.state(False)


class Rows(ui.Component):
    builds: tuple[Build, ...] = ui.state(())

    def render(self) -> ui.LayoutNode:
        return ui.stack(*(Row(build).keyed(build.id) for build in self.builds))
```

`Rows` can create its rows on every render. The first `Row` at a key starts a component, and later ones
only give it their arguments, so `open` survives until a render leaves that row out. Without a key, its
place is its position among the children of its class. Only the creator sets arguments, and they can
change later: read them where they are used, since a copy made in `setup()` stays as it was.

What `render()` gets back only says what to show. To read or call a child from its parent, create the
child in `setup()` or an action, keep it, and place it directly: `return self.child` or
`ui.stack(self.first, self.second)`. A component with its own `__init__` also has to be made that way.
Such an instance keeps its control namespace when reordered under the same parent. For one that is
stable across new instances or process restarts, use `child.keyed("editor")`.

`keyed()` returns an immutable placement reference; it neither modifies the child nor copies
its state. Keys are unique within a parent's render. To place the same instance twice under
one parent, use distinct keys: `ui.stack(editor.keyed("left"), editor.keyed("right"))`.
These placements share component state, loading, and services. Each renders in its own
context with separate control keys and runtime-owned layout state. Mounting happens at the first delivered
placement, and unmounting at the last removal. An instance can belong to only one runtime
at a time; cycles remain invalid. Replacing a child at the same key mounts the new instance
with its own state.

Keep dynamic children by an application key and update the collection in an action. The runtime
mounts and unmounts children when the delivered tree changes. Reusing a cached render therefore
preserves the same component identities and lifetimes as running it again.

## When to pass a key

Most elements need no `key`. The library names them by kind and order, as in the second menu of the
first section, so a menu keeps its page and a pager its place when text is added above them. Pass a key when:

- an element can move, or one of its kind can appear above it, and it must keep its page or open entry;
- a pager or menu changes what it lists and should start again at the first page, as with
  `key=collection.id`;
- `event.reveal(ref, key)` or `ctx.plan[ref, key]` looks the element up. More keys go further in, as in
  `ctx.plan[self.rows, row.id, "price"]`, without counting elements that have no key;
- it is a menu option or form field, where the key is the submitted value's name;
- a control uses `NAVIGATION_MODE` or another mode that accepts presses made before a redraw. Rendering
  one without a key raises `LayoutError`, because its place may since belong to another control.

A key is a string, an integer or a `UUID`. Use an ID from the data as it is, such as `key=build.id`, or one
generated when the row is created. A menu's callback gets back the same values it was drawn with, so
`event.selected[0]` is then an integer. A menu that submits to a route sends text, which the types of the
route's parameters convert. Two keys in one place must also differ as text: `1` and `"1"` do not.

Keys only need to differ within one component. A function that draws controls and may be used twice in
a component can wrap them in `ui.scope(key, ...)`, which keeps their keys separate too. Page buttons
returned by a `nav=` factory are separate for each pager.

## Loading, failures and slow loads

A component loads only where it is placed, so a child that is built but not shown costs nothing.
Put slow work in loading, not in `setup()`.

- `on_load` fetches what an instance needs before its first render. It runs once per instance,
  even when its arguments change; to load again, place a new instance or use a resource.
- `@ui.resource(pending=ui.resources.PendingMode.ATOMIC)` is for data that changes while the
  instance lives. Its loader's reactive reads are dependencies, and `invalidate()` forces a reload.
  Renders wait for the first value, then keep the last one while reloading.
- A default `@ui.resource` can render one region while the rest of the screen
  stays available. Its `.status` exposes `Pending`, `Ready` or `Failed` for custom flows.

```python
@ui.resource
async def results(self) -> list[Build]:
    return await self.search(self.query)


def render(self):
    return ui.stack(
        self.search_controls(),
        self.results.render(
            self.result_list,
            loading=ui.status("Searching…"),
            error="Could not load results.",
            keep_previous=False,
        ),
    )
```

Omit the callback when the loader returns a layout node. Indicators appear
after 0.2 seconds by default. Set `delay=0` for immediate feedback. Keep a
heading or controls outside the region to give the frontend something to
deliver while it loads. An otherwise empty screen waits for its resources.

By default, the previous result stays visible through refresh and failure.
Pass `refreshing=` to show a delayed update notice. Set `keep_previous=False`
when the old actions would refer to a different selection. A text error
includes Retry. For a custom error, pass a callback accepting
`ui.resources.Failure` and bind its `retry` handler to an action.

`ui.ErrorBoundary(child, fallback)` contains failures below it. When `on_load` or `render`
raises anywhere under the child, the boundary logs the error, keeps it in `boundary.error`,
and renders `fallback(boundary)`. Use `boundary.retry` as the handler of a Retry action to
place the child again. Errors from action handlers are not caught.

`ui.Suspense(child, fallback)` stops one slow part from holding back a whole message. While
the child still has `on_load` hooks or atomic resources to finish, the frontend delivers the
fallback in its place and edits the child in when they finish. A child with nothing to load
appears immediately. A failed load is raised to the nearest error boundary.
`ui.Suspense.load(fn, fallback)` shows what the async `fn` returns, so a one-off load needs
no component class.

```python
stats = ui.Suspense.load(partial(load_stats, build), ui.note("Loading stats…"))
self.stats = ui.ErrorBoundary(stats, self.stats_failed)
```

## Package boundaries

Use `squid_ui.runtime` for component lifecycle, services, presentation state, and
history. Import transactions, topics, resource types, and reactive diagnostics from
`squid_reactivity` or its submodules. Component declarations can use `ui.state`,
`ui.computed`, and `ui.resource`.

- `squid-i18n`: deferred translations, text formatting and localization
- `squid-reactivity`: transactional state and topic primitives
- `squid-ui`: semantic UI, shared composition, runtime, and scene vocabulary
- `squid-ui-html`: HTML composition, limits, and rendering
- `squid-ui-widgets`: reusable frontend-neutral application machines
- `squid-ui-discord`: discord.py rendering, delivery, sessions, and routing
- `squid-ui-slack`: Slack SDK drawing for messages, modals, and App Home
- `squid-storage`: portable persistence contracts and backends
- `squid-replication`: optional replicated-state backends

## Querying UI trees

Use `squid_ui.selectors` for read-only queries in tests and inspection tools:

```python
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import query, select, index_tree
from squid_ui.authoring.semantic import Action

# Rendering is explicit. query accepts existing nodes, scenes, or component trees.
tree = render_component_tree(screen)
save = select(Action).key("save")
match = query(tree, save.qualified_key("editor", "save")).one()
assert match.node.available
```

`select(Type)` includes subclasses; `select(instance)` matches that exact object by
identity, including all its placements. Refine it with `key`, `qualified_key`, `attr`,
`has_attr`, `text`, `label`, or a read-only `where` predicate. Text and labels match
exactly by default; `contains=True` or a compiled regular expression opts into
partial matching. Queries accept `localization=...` and otherwise resolve text
against the neutral locale. Text matches a node's own content, not its descendants.

Compose selectors with `descendants`, `children`, `next_sibling`, `following_siblings`,
`has`, `intersect`, `union`, and `excluding`. For example, `select(Editor).key("editor").descendants(save)` selects
save controls inside that component placement. `query(tree, save, within=match)`
searches a matched subtree in a shared tree index, excluding its root unless `include_scope=True` is set.
`scope()` explicitly matches that root. Scoped relations cannot consult ancestors
outside the subtree; `has` evaluates its inner selector relative to each candidate.

Results provide `all()`, `one()`, `optional()`, `exists()`, and `count()`. `one()` and
`optional()` raise `QueryError` on ambiguity, with occurrence paths and keys.
Matches expose `node`, `path`, `owner`, `key`, and `qualified_key`, which is the key after
those of the components around it. `key` is None unless the author gave one. Repeated objects
are distinct occurrences; unions deduplicate occurrences in depth-first tree order.
Paths for unkeyed nodes are addresses within a tree index, not persistent identities.

`query(tree, selector)` indexes its input automatically. Rendered `ComponentTree`
and planned `Scene` values retain one index, so repeated queries can share scopes
and compare match order directly. A new render gets a new index. For mutable lists,
native views, or custom child adapters, indexing happens on each query; use
`tree = index_tree(nodes)` when several queries should share one topology.
`precedes` uses depth-first order (ancestors precede descendants); sibling selectors
require a shared parent. Queries do not implicitly render a live component.

A `ComponentTree` retains authored boundaries and local keys, including all layout
alternatives before planning. It describes authored UI, not what a frontend finally
shows. Indexing raw nodes inspects exactly those nodes without recovering component
ownership or undoing namespacing. Custom trees can pass a `children` adapter yielding
`(edge_name, child)` pairs. Traversal follows declared UI edges, never arbitrary
application records or callbacks, and rejects ancestor cycles.

A `TreeIndex` retains node references and fixed topology. Type and key indexes narrow
candidate searches, but queries reevaluate attributes, predicates, and localized
text every time. Match results are not cached. Parsed selector strings use a bounded
cache keyed by their source and type registry.

For tests, `squid_ui.testing.render_index(component)` combines explicit rendering
and indexing. Existing `find` and `find_all` keep their general dataclass traversal
and assertion behavior.

Pass a CSS-inspired string directly to `query`, or compile it with `parse` for reuse:

```python
from squid_ui.selectors import parse

save = parse('Editor[key="editor"] Action[key="save"]', types={"Editor": Editor})
query(tree, save).one()
query(tree, "Actions:has(> Action[available=false])").all()
query(tree, 'Editor[key="editor"]', types={"Editor": Editor}).one()
```

String queries return `Match[object]`; typed selectors preserve their inferred node type.
Semantic type names and qualified planned-scene names such as `scene.Button` and
`scene.HtmlElement` are built in. Planned Discord, HTML, and Slack scene trees use
their declared display edges, including controls and options. Attributes, action
references, assets, pager records, and extension payloads remain metadata. Register
component or primitive names explicitly with `types={...}`; parsing never imports or evaluates names. Supported syntax is
`*`, types, `[attribute]`, `[attribute=value]`, string prefix `^=`, suffix `$=`,
and substring `*=`, descendant whitespace, `>`, adjacent sibling `+`, subsequent
sibling `~`, comma unions, `:scope`, `:is(...)`, `:not(...)`, and
`:has(...)`. Values use JSON literals, including double-quoted strings, booleans,
numbers, and `null`. Malformed or unsupported syntax raises `SelectorSyntaxError`
with a source offset. CSS IDs, classes, escaping, and positional pseudo-classes
are outside this subset.

Typed string filters are `attr_starts_with`, `attr_ends_with`, and `attr_contains`.
Missing or non-string values do not match. Attribute paths follow explicit dotted
attributes, so `select(Lines).attr("overflow.key", "results")` selects the owner of
a pagination policy without turning that policy into a UI child. The string form
is `Lines[overflow.key="results"]` with `types={"Lines": Lines}`.

Native Discord UI queries live in `squid_ui.ext.discord.testing`:

```python
from squid_ui.ext.discord import testing as discord_testing

save = discord_testing.query(view, 'Button[label="Save"]').one()
# A staged harness inspects its latest delivered views, without rendering again.
save = staged.query('Button[label="Save"]').one()
```

These inspect native Discord items and their native attributes (`custom_id`,
`disabled`, etc.), not authored controls or reconstructed semantic keys. Nested
containers, section accessories, select options, and modal inputs are supported.
Use `discord_testing.index_tree(view)` or `staged.index()` for shared scopes or
ordering. `staged.query(selector, view=candidate)` explicitly inspects a candidate
view; the default keeps pending renders separate from committed output.

Framework wording is supplied through `Chrome`. Its defaults are English; applications
own translated labels and callbacks, including their catalogs. Pass plain localized
strings or deferred `TextLike` values to override them. Deferred application text is
still resolved with the render or session localization.

Standalone helpers accept `chrome=`, including `page_jump_form` and
`FormSpec.evaluate`. A field can also carry its own `chrome` for direct parsing.
Mounted form submissions use the mount's chrome. Framework packages ship no
translation catalogs; applications can use any localization system to supply wording.
