# squid-ui-widgets

Reusable [Squid UI](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui/README.md) components and state machines. The API is in alpha.

```python
import squid_ui as ui
import squid_ui_widgets as widgets


async def chosen(event: widgets.TransitionEvent[widgets.DecisionState]) -> None:
    event.source.finish_on_success()


panel = widgets.confirm("Delete this build?", on_confirm=chosen)
```

## What is here

| | |
|---|---|
| `Agreement` | multi-party consent, keyed by actor |
| `Browser` | overview and detail over a resource-backed source |
| `CollectionEditor` | add, remove and reorder a typed collection |
| `Decision`, `confirm` | a one-way choice, and the two-option shell over it |
| `Editor` | sectioned form editing with unsaved-change tracking |
| `SearchPicker`, `Selection` | search a source and share ordered picks with other controls |
| `Menu`, `Tabs` | routed navigation between panels |
| `MultiChoice` | grouped multi-select with a commit policy |
| `RankedList`, `SourceRankedList` | ordered lists, in memory or paged from a source |
| `tally`, `TallyOption` | host-counted polls with optional voting and withdrawal |
| `Wizard` | multi-step flow with a review step |
| `StateMachine`, `ComponentDriver`, `RouteDriver` | the shells the rest are composed from |

Bind custom pickers with `editor.selection_action(state)` and row controls with
`state.entry_action("remove")` while rendering. Reloads invalidate actions when
the affected rows change. Base custom identities on unique, immutable fields.
For opaque values, pass a fresh `source_revision=` to `initial_from` on reload.

## Custom layouts

Pass `layout=` to tabs, a wizard, an editor or a decision. A layout
receives the current state and builders for the same controls used by
the default widget. For example, put the active tab's content first
and always use a menu for navigation.

```python
def layout(view: widgets.TabsControls):
    return ui.stack(*view.content, view.menu())
```

Use `Browser(toolbar=...)` to place detail navigation alongside your
own actions. See [custom components](https://github.com/redstone-squid/Redstone-Squid/blob/master/docs/plans/squid-ui-composition.md)
for shared selections, browsing sessions and editor footers.

## Keeping state between renders

Construct `Tabs` or `Wizard` once per mount. Return the component directly or
include it in a container such as `ui.stack(self.tabs)`. The component keeps its
selection or answers in `machine_state`. Supply `initial_state` to restore them.

- `Tabs(..., key="views", initial="builds", on_change=callback)` selects a default tab by
  key. An explicit `initial_state` takes precedence. Call `focus(key)` to switch
  tabs without firing the user callback.
- `Wizard(..., on_finish=callback)` passes the callback the transition event
  and answers on the current branch. Call `event.source.finish_on_success()`
  to close the presentation. If you leave it open, returning to a step and
  completing it again can call the callback again.

For routed controls, use `machines.Tabs` or `machines.Wizard` with `RouteDriver`
and a state codec. A mounted component exposes its definition through
`.machine`. Give each mount its own child component instances.

## Browsing collections

Pass a sequence, source, or existing reactive `BrowseSession` to `Browser`.
Keep the browser on the parent component so returning preserves its page.
Local sequences and `ListSource` show their rows on the first render.

```python
self.browser = widgets.Browser(
    records,
    identity=lambda record: str(record.id),
    label=title,
    detail=detail,
    pagination=ui.pages.numbered(size=15, adjustable=True, maximum=25),
)
```

`ui.pages.auto()` numbers complete slices from `ui.sources.OffsetSource` and
follows tokens from `ui.sources.CursorSource`. Use `ui.pages.windows()` for
sequential navigation. Override inherited controls with `ui.nav.steps`,
`ui.nav.jump`, `ui.nav.select`, `ui.nav.auto`, or a function taking `ui.nav.Controls`.

On a supplied session, configure pagination and optionally seed `initial` with a
`Batch`. Use `session.open(key)`, `step(-1)`, `step(1)` and `back()` for detail
navigation. Bind controls with `session.controls(key=...)` during render so stale
clicks are ignored. Render rows from `controls.items` and read `session.items` in handlers.
Use `await session.restore_focus(key)` to reopen a detail
after rebuilding a list. For a remote read, wait in
`on_load` to send the page or a retry button in the first response.

```python
async def on_load(self) -> None:
    if (operation := self.browser.session.operation) is not None:
        await operation.resolve()
```

Set collection labels in `Chrome` for all screens. Use
`copy=widgets.LoadingCopy(failed="Could not load records.")` on a browser to
override just that message.

Next reads every rendered part before fetching another group. The position
button edits the one-based page and optional size together. Use `footer=True`
for an additional count. The detail factory must be safe to retry.

Descendants can read `navigator = ui.use(ui.nav.current)`. Its `page_size`,
`can_next`, and `can_previous` are reactive. Both `navigator.go_to_page(3)` and
the `on_seek` callback on custom controls take one-based page numbers.

`navigator.reveal(key)` shows an overview row. Implement `locate` on the source
to reveal unloaded rows and follow items that change pages on refresh.
Use `event.reveal(ref)` for authored elements. The last reveal for a region wins.
Custom presenters should observe `operation.status` to schedule pending reads.
