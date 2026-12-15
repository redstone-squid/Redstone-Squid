# Scoped plugins for Squid UI

Proposed design for the portable Python packages. A plugin assembles a shared
model or service for one component subtree. An extension point collects values
from several plugins. A screen writer should be able to choose a set of editor
features once and reuse it across Discord, Slack and HTML.

[Owl plugins](https://github.com/odoo/owl/blob/master/doc/v3/owl/reference/plugins.md)
inspire the scoped dependencies. [Owl resources](https://github.com/odoo/owl/blob/master/doc/v3/owl/reference/resources.md)
inspire ordered contributions. Squid UI already uses `Resource` for asynchronous
data. Keep that meaning. The [backend design](backend-plugins.md) shares the
idea of explicit installation, but its process plans have no component lifetime.

## Start with the problem a plugin solves

| Need | Use |
| --- | --- |
| A field on one component | `state` |
| Two known siblings edit the same model | Pass a `Reactive` instance |
| Descendants borrow a value | `ContextKey`, `provide` and `inject` |
| A component runs one monitor | `own` a `ManagedService` |
| Independently selected features build on each other | Install a plugin scope |
| Several features contribute validators to one editor | Give that scope an extension point |

Keep [the diagnostics monitor](../../squid/bot/diagnostics/screen.py) on
`own`. A wrapper there would add an extra name without removing any wiring.

## Authoring surface

Use a typed `ContextKey[T]` as the exported identity and a synchronous factory
as the implementation. A factory can return a plain value, a reactive model or
a managed service. No required base class. Below, `Notices` is a reactive model
and `Clipboard` holds copied values inside the workspace. It takes notices and exposes
an async press handler.

```python
NOTICES = ui.ContextKey[Notices]("notices")
CLIPBOARD = ui.ContextKey[Clipboard]("clipboard")


def clipboard(scope: ui.PluginInputs) -> Clipboard:
    return Clipboard(scope.use(NOTICES))


class Workspace(ui.Component):
    def __init__(self) -> None:
        self.plugins = self.install(
            ui.plugin(CLIPBOARD, clipboard),
            ui.plugin(NOTICES, lambda _: Notices()),
        )
        self.toolbar = Toolbar()

    def render(self) -> ui.LayoutNode:
        self.plugins.provide(self)
        return self.toolbar.keyed("toolbar")


class Toolbar(ui.Component):
    def render(self) -> ui.LayoutNode:
        clipboard = self.inject(CLIPBOARD)
        return ui.action_row(ui.action("Copy", clipboard.copy, key="copy"), key="tools")
```

These are proposed signatures. Export them from `squid_ui`. Keep implementation
in `squid_ui.runtime` and widget-specific keys with their consumers.

| Call | Contract |
| --- | --- |
| `plugin(key: ContextKey[T], build: Callable[[PluginInputs], T])` | Describe one fresh local export |
| `Component.install(*declarations) -> PluginScope` | Resolve once during setup, before ownership seals |
| `PluginInputs.use(key: ContextKey[T]) -> T` | Resolve a declared local dependency while building |
| `PluginScope.get(key: ContextKey[T]) -> T` | Read a resolved local export outside render or inside it |
| `PluginScope.provide(owner)` | Publish the resolved exports through the owner's existing render context |
| `contribute(point: ExtensionPoint[T], key: str, build: Callable[[PluginInputs], T], *, sequence: int = 100)` | Describe one named contribution |
| `items(point: ExtensionPoint[T]) -> tuple[T, ...]` | Resolve during construction or read the frozen result from the scope |

Return an opaque declaration from both builders. Type-check each key and factory
together before collecting heterogeneous declarations. Keep type erasure inside
the implementation. Type fixtures should show inferred results and reject a
factory returning the wrong type. Use identity for keys and points. Names only
appear in diagnostics. A scope belongs to exactly one component instance.

## Construction and visibility

1. Allow one installation per owner before its first render. Reusable bundles
   unpack into the same call. Index declarations and reject duplicate export
   keys or duplicate item keys within a point before invoking factories.
2. Resolve eagerly in declaration order. On a dependency read, resolve the
   requested factory first and memoize its result. Track the active path through
   exports and individual contributions. Report a missing key with the requesting
   path or a cycle such as `editor → validators[dates] → editor`. A point with
   no contributions yields an empty tuple. Expire factory inputs on return.
3. Factories run synchronously, with no I/O, subscriptions, tasks or writes to
   existing models. Build fresh state per owner. On failure discard the
   incomplete scope and fail owner construction. Never publish partial results.
4. Register each local managed export through [Component.own](../../packages/squid-ui/src/squid_ui/runtime/definition.py)
   after resolution. Contributions are passive values or callbacks. Any work
   they need belongs to a managed export. Reject a service owned elsewhere.
   A failed installation makes the owner unusable. Constructor failure cannot
   start work.
5. Freeze membership. `provide` simply calls the owner's existing `provide` for
   each export on every render. The owner uses `get` for its own dependencies.
   Descendants use `inject` and can still supply ordinary context values.
   Use default identity matching for plugin keys. A custom `cache_version`
   could reuse a callback bound to a different instance, so reject it on exports.

**Scope follows the owner, context follows the placement.** One toolbar
instance may render beneath two workspaces. Each render binds the clipboard
it sees to that placement's action. Saving the result to `self.clipboard`
would let the last render win. An ambient `self.use(Clipboard)` in a later
handler would have no render context. Keep the existing binding and stale
control checks in the frontend.

A nested workspace shadows exported keys for its descendants. Its factories
cannot implicitly borrow from an ancestor because construction precedes
placement. Pass any shared dependency explicitly to the factory closure.
Borrowed services stay with their original owner. Shadowing notices alone
doesn't rewire a clipboard already constructed by the parent. Install both
locally when they must change together. Use a root component for screen-wide
scope. Longer-lived clients belong to the application or session.

## Extension points · an editor example

[Editor](../../packages/squid-ui-widgets/src/squid_ui_widgets/editor.py) already
takes sections and one aggregate `validate` callback. Compose the callback
before constructing the editor. Keep the state machine unaware of plugins.

```python
type Validator = Callable[[EditorValues], Iterable[FormIssue]]
VALIDATORS = ui.ExtensionPoint[Validator]("editor.validators")

plugins = self.install(
    ui.contribute(VALIDATORS, "dates", lambda _: check_dates, sequence=20),
    ui.contribute(VALIDATORS, "limits", lambda _: check_limits, sequence=10),
)
validators = plugins.items(VALIDATORS)

def validate(values: EditorValues) -> tuple[FormIssue, ...]:
    return tuple(issue for check in validators for issue in check(values))

self.editor = Editor("Build", sections, validate=validate)
```

`Editor.issues` still reports section problems first, then limits, then dates.
Sort by ascending sequence and break ties by declaration order. Keys are stable
within a point and never overwrite another entry. A factory requesting
`items` receives the entire ordered tuple regardless of declaration order.
Keep contributions local. An editor inside another editor must not silently
inherit validators. Export the assembled model to share it.

Freeze membership because sections, control keys and pending edits must agree
throughout an interaction. Reactive reads inside render still invalidate it.
For example, a contributed action can read whether undo is available. Keep
validators pure over their input and use the same validation on Save. Enforce
business rules again in core. If a simple ordered tuple of functions suffices,
use that instead of introducing a public extension point.

## Delivery and failure

| Transition | Observable result |
| --- | --- |
| Construct or inspect a tree | Models available, no service runs |
| Prepare then discard | No activation or teardown. Previously delivered bindings remain authoritative |
| Commit the first placement | Existing service owner activates once. Render may have shown pending state |
| Add another placement, hide or move one | Same models and runs. Visibility hooks remain per placement |
| Remove the final placement | Existing lifecycle cancels work and coordinates cleanup with ancestor owners |
| Remount that instance | Model state survives. Fresh runs wait for prior cleanup |
| Replace the owner with a new instance | Fresh scope even if the placement key is reused |

Use the [existing lifecycle](../../packages/squid-ui/src/squid_ui/runtime/lifecycle.py)
and [service execution rules](../../packages/squid-ui/src/squid_ui/runtime/services/runs.py).
Construction order guarantees references, never readiness. Expose pending and
failed states reactively. If two operations need ordered acquisition and
reverse cleanup, put them in one managed run with context managers. Report
run failures through the existing host. A failure after delivery cannot undo
a message already sent. No plugin hooks in the planner, renderer or adapters.

Discarding a render drops its candidate subscriptions. It cannot undo arbitrary
Python mutations. Keep render read-only, write declared state through normal
interaction transactions and acquire external resources inside `run`. Never
serialize scopes, task handles or callbacks. Restore durable screen data and
rebuild dependencies from the trusted screen definition.

## Adoption decision

1. Prototype the workspace example privately with existing context and ownership.
   Verify two placements bind different actions, replacing one scope invalidates
   cached bindings, and an abandoned candidate starts no work. Reuse existing
   service tests for remount, last removal and failed setup.
2. Add typed factories only if composing two real feature bundles removes
   repeated construction and publishing code. Check dependency diagnostics
   and isolation between two screen instances. Keep simple components unchanged.
3. Try independent editor validators against the existing explicit and immediate
   commit paths. Ship `ExtensionPoint` separately only if consumers need keyed
   ordering across bundles. Otherwise keep a tuple and the existing callback.

This sequencing allows the editor experiment to fail without committing the
runtime to dynamic registration, a second reactivity system or a new lifecycle.
