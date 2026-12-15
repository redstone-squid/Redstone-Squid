# Context and plugins in Squid UI

Proposed API for the portable Python packages. **Read a dependency with
`ui.use(source)`.** The owner decides how to supply it.

A browser already has a navigation session. It shares that session during
render. A workspace can instead install a plugin to construct a clipboard
once and share it for the workspace's lifetime.

| | Navigation | Clipboard |
| --- | --- | --- |
| Owner | `ui.provide(nav.current, session)` | `self.install(clipboard, notices)` |
| Reader | `ui.use(nav.current)` | `ui.use(clipboard)` |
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

| Current spelling | Proposed spelling |
| --- | --- |
| `self.provide(nav.current, session)` | `ui.provide(nav.current, session)` |
| `self.inject(nav.current)` | `ui.use(nav.current)` |
| `self.inject(CHROME_CONTEXT)` | `ui.use(chrome.current)` |
| `self.inject(CHROME_CONTEXT, DEFAULT_CHROME)` | `ui.use(chrome.current, default=chrome.default)` |
| `runtime.set_context(LOCALIZATION_CONTEXT, locale)` | `runtime.set_context(chrome.localization, locale)` |

The frontend still owns the root bindings. Keeping the default at the read
site lets portable widgets work standalone while Discord navigation can
require its configured wording. A missing required value raises `LookupError`.
An explicitly provided `None` counts as a value.

## Installing a plugin

Start with two ordinary reactive models. The clipboard stores text inside
one workspace. It has no access to the reader's system clipboard.

```python
from typing import override

import squid_ui as ui


class Notices(ui.Reactive):
    message: str = ui.state("")

    def show(self, message: str) -> None:
        self.message = message


class Clipboard(ui.Reactive):
    text: str = ui.state("")

    def __init__(self, notices: Notices) -> None:
        self.notices = notices

    def copy(self, text: str) -> None:
        self.text = text
        self.notices.show("Copied to workspace")
```

You can construct `Clipboard(Notices())` directly. To share the models,
declare a factory for each with `ui.plugin`. The `Notices` constructor takes
no arguments. The clipboard factory asks for the workspace's notices.

```python
notices = ui.plugin(Notices)


@ui.plugin
def clipboard() -> Clipboard:
    return Clipboard(ui.use(notices))
```

In `Workspace(Toolbar("Build #42"))`, the toolbar writes to the clipboard
and the workspace displays the resulting notice.

```python
class Workspace(ui.Component):
    def __init__(self, toolbar: Toolbar) -> None:
        self.install(clipboard, notices)
        self.toolbar = toolbar

    @override
    def render(self) -> ui.LayoutNode:
        message = ui.use(notices).message
        return ui.stack(self.toolbar.keyed("toolbar"), ui.note(message) if message else None)


class Toolbar(ui.Component):
    def __init__(self, text: str) -> None:
        self.text = text

    @override
    def render(self) -> ui.LayoutNode:
        target = ui.use(clipboard)
        text = self.text

        async def copy(event: ui.PressEvent) -> None:
            target.copy(text)

        return ui.stack(ui.paragraph(text), ui.action_row(ui.action("Copy", copy, key="copy")))
```

**Bind the action during render.** The same toolbar instance can appear in
two workspaces. Each placement captures its own clipboard and displayed text.
Storing a clipboard on the toolbar would let the last render win. Calling
`ui.use` inside the later press handler would have no current placement.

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

Implement the two active scopes inside `squid_ui.runtime`. Use a short-lived
factory resolver and the [render context](../../packages/squid-ui/src/squid_ui/runtime/expansion.py)
already used for injection. Restore the previous scope on every exit and
expire the active frame so a copied Python context cannot extend its lifetime.
Give inline components read access only, or an inline label could accidentally
change a sibling. Apply the same rules in static rendering and suspense
fallbacks. Preserve context comparison in cached renders. A replacement plugin
must invalidate a cached callback even if its display text is identical.

## Optional extension points

[Editor](../../packages/squid-ui-widgets/src/squid_ui_widgets/editor.py) takes
one aggregate validator. When independent packages supply checks, let its
factory read an ordered collection using the same API. The following example
assumes the host supplies the sections and the two check functions.

```python
type Validator = Callable[[EditorValues], Iterable[FormIssue]]
validators = ui.ExtensionPoint[Validator]("editor.validators")


@ui.plugin
def build_editor() -> ComponentDriver[EditorState]:
    checks = ui.use(validators)

    def validate(values: EditorValues) -> tuple[FormIssue, ...]:
        return tuple(issue for check in checks for issue in check(values))

    return Editor("Build", sections, validate=validate).build_component()


class BuildWorkspace(ui.Component):
    def __init__(self) -> None:
        self.install(
            build_editor,
            ui.contribute(validators, "dates", check_dates, sequence=20),
            ui.contribute(validators, "limits", check_limits, sequence=10),
        )

    @override
    def render(self) -> ui.LayoutNode:
        return ui.use(build_editor).keyed("editor")
```

Group contributions before resolving factories. Reject duplicate item keys
within a point. Sort by sequence, breaking ties by declaration order.
`ui.use(validators)` in a factory returns a frozen local tuple, empty if no one
contributed. Keep points local to installation so nested editors never pick
up a parent's checks. The editor reports section issues first, then limits,
then dates. Keep business rules in core.

## Delivery and rollout

[Component lifecycle](../../packages/squid-ui/src/squid_ui/runtime/lifecycle.py)
still controls [managed services](../../packages/squid-ui/src/squid_ui/runtime/services/runs.py).
Inspection and discarded renders start no work. First delivery activates
services once. Removing the last placement cancels them. Remounting the same
owner keeps model state and waits for prior cleanup before starting fresh runs.
Construction order guarantees references only. Render pending and failed
states explicitly. An abandoned candidate cannot undo arbitrary model writes.

1. Migrate ordinary context first. Replace `inject`, component `provide` and
   the exported constant names together across core, widgets, adapters and
   examples. Exercise root locale changes, inline reads and cached placements.
2. Add plugins when two real feature bundles benefit from shared construction.
   Verify type inference, dependency errors and isolation by rendering one
   toolbar in two workspaces and discarding a replacement. Reuse existing
   service tests for activation, cleanup and remount.
3. Ship extension points only when independent bundles need ordering and
   duplicate detection. A tuple suffices when one caller owns all the checks.

[Owl plugins](https://github.com/odoo/owl/blob/master/doc/v3/owl/reference/plugins.md)
inspired scoped dependencies and [Owl resources](https://github.com/odoo/owl/blob/master/doc/v3/owl/reference/resources.md)
inspired ordered contributions. The [backend proposal](backend-plugins.md)
keeps process composition separate from the UI runtime.
