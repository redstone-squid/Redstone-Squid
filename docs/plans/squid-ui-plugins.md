# Context and plugins in Squid UI

Use `ui.use` in render and `event.use` in a handler. The source determines
what the reader gets.

| | Borrowed context | Installed plugin | Extension point |
| --- | --- | --- | --- |
| Owner | `ui.provide(nav.current, session)` | `self.install(Clipboard, Notices)` | `self.contribute(draft.checks, check_date)` |
| Render | `ui.use(nav.current)` | `ui.use(Clipboard)` | `ui.use(draft.checks)` |
| Handler | Capture the session in render | `event.use(Clipboard)` | `event.use(draft.checks)` |
| Nested owners | Nearest value | Nearest instance | All contributions, outermost first |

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

## Contributing to a screen

Group points in the module for the feature that receives contributions.
The [build card](../../squid/bot/catalogue/browse.py) places
[`build.shortcuts`](../../squid/bot/catalogue/build.py) first in the action
row and `build.sections` below the controls. On approved builds it waits
for **More** before reading `build.actions`,
so [BuildLineage](../../squid/bot/submission/ui/lineage.py) can skip the
successor query until then. [BuildReview](../../squid/bot/catalogue/build_review.py)
owns the confirmation that replaces the controls during review.

[DraftSchematics](../../squid/bot/submission/ui/draft_tools.py) contributes
to [`draft.checks` and `draft.file_tools`](../../squid/bot/submission/draft.py).
The [draft editor](../../squid/bot/submission/ui/drafts.py) and
[saved build editor](../../squid/bot/submission/ui/build_edit.py) both install
[RecordImpact](../../squid/bot/submission/ui/impact.py). Each places
`sl.use(self.impact).action` in its own row and supplies its own preview loader.

Declare each point once. A component can call `self.contribute(point, value)`
during setup even if it installs no plugins. A plugin factory calls
`ui.contribute(point, value)`. During render, `ui.use(point)` returns a tuple
of contributions, empty when nobody contributed. A handler can read the
same contributions with `event.use(point)`.

Contributions follow the path from the root to the reader. Each owner's
`install` call contributes at its position among the owner's declarations.
Factories contribute in the order listed, even when a dependency runs first.
Factories cannot read an unfinished point. If installation fails, the
[resolver](../../packages/squid-ui/src/squid_ui/_context.py) publishes none
of its contributions.

## Resolving dependencies

Call `self.install` once during setup. Each synchronous factory can request
another factory in that call using `ui.use`. The resolver builds each once
and reports missing dependencies or cycles with the chain of factory names.

Factories run before placement. They have no ancestor context. Installing
different notices on a child leaves an inherited clipboard attached to its
original notices. Install both locally to change that relationship.

Only ordinary context keys accept `default=`. A component can provide a
value during render. Inline components can read it. A copied Python context
cannot extend the render's lifetime.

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
inspired scoped dependencies. See the [backend design](backend-plugins.md)
for process-wide contributions.
