# Context and plugins in Squid UI

Read a dependency with `ui.use(source)` in render. In a handler,
`event.use(plugin)` reads a plugin installed by the control’s owner or an ancestor.

A browser already has a navigation session. It shares that session during
render. A workspace can instead install a plugin to construct a clipboard
once and share it for the workspace's lifetime.

| | Navigation | Clipboard |
| --- | --- | --- |
| Owner | `ui.provide(nav.current, session)` | `self.install(Clipboard, Notices)` |
| Render | `ui.use(nav.current)` | `ui.use(Clipboard)` |
| Handler | Capture the session during render | `event.use(Clipboard)` |
| Instance can change when | The browser renders again | A different workspace supplies it |
| Who manages its lifetime | The original owner | The installing component |

Keep a field on one component as `state`. Pass a shared model directly when
the collaborators already know each other. Keep the
[diagnostics monitor](../../squid/bot/diagnostics/screen.py) on `self.own`.
Plugins help when independently selected features build on each other.

## Sharing an existing value

[SearchPicker](../../packages/squid-ui-widgets/src/squid_ui_widgets/search_picker.py)
can render before the first search. Once a session exists, the picker shares
it with its children and reads the parent's choice of navigation controls.

```python
ui.provide(nav.current, session)
bindings = SourceBindings(session, self.key, chrome, ui.use(nav.factory, default=nav.auto))
```

A descendant can now read `navigator = ui.use(nav.current)`. It gets the same
typed navigation interface whether the parent is a picker or a browser.

Keep [ContextKey](../../packages/squid-ui/src/squid_ui/context_keys.py) for
declaring ordinary context. A type alone cannot distinguish two strings such
as a title and a caption. Declare each key once, name it for its role and
compare by identity. The string is for diagnostics. Keep `ui.context(...)`
for the existing layout callback.

```python
title = ui.ContextKey[str]("title")
caption = ui.ContextKey[str]("caption")
```

The frontend still owns the root bindings. Keeping the default at the read
site lets portable widgets work standalone while Discord navigation can
require its configured wording. A missing required value raises `LookupError`.
An explicitly provided `None` counts as a value.

## Installing a plugin

The clipboard stores text inside one workspace. It has no access to the
reader's system clipboard. Both classes below are ordinary reactive models.

```python
from typing import override

import squid_ui as ui


class Notices(ui.Reactive):
    message: str = ui.state("")

    def show(self, message: str) -> None:
        self.message = message


class Clipboard(ui.Reactive):
    text: str = ui.state("")

    def __init__(self) -> None:
        self.notices = ui.use(Notices)

    def copy(self, text: str) -> None:
        self.text = text
        self.notices.show("Copied to workspace")
```

In `Workspace(Toolbar("Build #42"))`, the toolbar writes to the clipboard
and the workspace displays the resulting notice.

```python
class Workspace(ui.Component):
    def __init__(self, toolbar: Toolbar) -> None:
        self.install(Clipboard, Notices)
        self.toolbar = toolbar

    @override
    def render(self) -> ui.LayoutNode:
        message = ui.use(Notices).message
        return ui.stack(self.toolbar.keyed("toolbar"), ui.note(message) if message else None)


class Toolbar(ui.Component):
    def __init__(self, text: str) -> None:
        self.text = text

    async def copy(self, event: ui.PressEvent) -> None:
        event.use(Clipboard).copy(self.text)

    @override
    def render(self) -> ui.LayoutNode:
        return ui.stack(ui.paragraph(self.text), ui.action_row(ui.action("Copy", self.copy, key="copy")))
```

A toolbar can appear in two workspaces. Each press uses the clipboard
of the workspace containing that button. Storing a clipboard on the
toolbar would let the last render win.

## Rules for resolving a value

| Where | `ui.use(key)` | `ui.use(plugin)` | `ui.provide(key, value)` |
| --- | --- | --- | --- |
| Plugin factory | Error | Local installation | Error |
| Component render | Current placement | Nearest installation | Update this render's local bindings |
| Inline stateless render | Enclosing render | Nearest installation | Error |
| Constructor outside a factory, load, handler or background work | Error | Error | Error |

1. Call `self.install` once during setup, before ownership seals. Index the
   declarations first and reject duplicates. Resolve them eagerly. On a
   dependency read, build that declared dependency first and memoize it.
   Never start undeclared plugins. Report missing dependencies and cycles
   with the chain of factory names.
2. Factories run synchronously, before placement. They cannot see ancestor
   context, start work or mutate existing models. Build fresh state per
   owner. On failure abandon construction. After resolution, register managed
   exports with [Component.own](../../packages/squid-ui/src/squid_ui/runtime/definition.py).
   Borrowed services retain their original owner.
3. At render entry, overlay the owner's frozen exports on a copy of the
   inherited bindings. Use private identity keys for plugins. Ordinary
   `ui.provide` can only write a `ContextKey[T]` with a value of type `T`.
   It affects subsequent reads and children of this placement. Only ordinary
   keys accept `default=`. Reading outside a scope raises `RuntimeError`
   even with a default.
4. Nested workspaces can shadow plugins. Installing different notices alone
   leaves an inherited clipboard attached to its original notices. Install
   both locally to change that relationship. Pass shared clients explicitly
   into construction when they outlive a workspace.

The [runtime](../../packages/squid-ui/src/squid_ui/_context.py)
restores the previous scope on exit. A copied Python context cannot extend
the render's lifetime. Inline components can only read values so they cannot
change a sibling's context. Replacing an installation invalidates cached
callbacks even if the display text is identical.

## Delivery and cleanup

Only factories returning a [ManagedService](../../packages/squid-ui/src/squid_ui/runtime/services/runs.py)
need a running execution host. Resolve dependencies during construction.
Acquire external resources in `run` and release them in its cleanup. Services
on one component start independently. A dependency may still be starting
when the first message arrives. Use one managed run for operations that
need ordered acquisition and cleanup.

[Component lifecycle](../../packages/squid-ui/src/squid_ui/runtime/lifecycle.py)
controls activation. Inspection and discarded renders start no work. First
delivery activates services once. Removing the last placement cancels them.
Remounting the same owner keeps model state and waits for prior cleanup before
starting fresh runs.

## Handler lookup

The [planner](../../packages/squid-ui/src/squid_ui/planning/composition.py)
tracks which component produced each control. A root button named
`left.other` still belongs to the root when a sibling is keyed `left`.
The [interaction scope](../../packages/squid-ui/src/squid_ui/interactions/scope.py)
binds that placement and its installed models to the action. It also
resolves `event.reveal(ref)` relative to the control after a successful commit.

A handler keeps the same model references across an await, even if a new
workspace replaces its ancestor. The next accepted press uses the delivered
binding. A discarded redraw leaves that binding unchanged. A reference
doesn't prolong a managed service's run.

Recast events share the original invocation. Lookup expires when the
handler exits. A form submission gets a fresh invocation using its form's
binding. Ad hoc forms keep the binding that opened them. A Discord child
screen returns its result to a fresh action on the parent screen.

Capture ordinary context and any displayed value that must stay fixed
during render. A component can read an inherited key and then provide
a different value to its children, so that key has no single handler value.

## Design choices

An installed zero-argument callable is both factory and lookup key. This
keeps ordinary classes usable without a plugin base class or decorator.
A named factory can supply constructor arguments to an existing model.
Use the factory itself as the key. Two factories returning the same type
can coexist. Keep a stable reference, since two evaluations of the same
bound method can produce distinct objects.

[Owl plugins](https://github.com/odoo/owl/blob/master/doc/v3/owl/reference/plugins.md)
inspired scoped dependencies. Ordered extension points remain deferred.
For now an editor owner can combine its validators in a tuple and supply
one aggregate callback. See the [backend design](backend-plugins.md) for
process-wide contributions.
