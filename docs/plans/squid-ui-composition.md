# Reusing widget behavior in custom components

Widgets follow the same pattern as [pagination](navigation.md). The widget
supplies the controls and your component decides where they go. Keep the
widget or session for the life of the mount. Build its controls during render.

## Choose a layout

Pass `layout=` a function that receives a view of the current state and
returns ordinary Squid UI content. The [profile editor](../../squid/bot/accounts/profile_editor.py)
keeps the editor body and puts its own actions beside Save or Back.

```python
def layout(self, view):
    return view.render(
        footer=ui.action_row(
            view.save(),
            view.back(),
            *ui.history_actions(self.history, hide_unavailable=True),
            ui.action("Cancel", self.cancel, key="cancel"),
            key="draft",
        )
    )
```

| Widget | Read | Build |
| --- | --- | --- |
| `widgets.Tabs` | `current.key` and `content` | `select(key)`, `menu()` or the adaptive `render()` |
| `widgets.Decision`, `widgets.confirm` | `prompt`, keyed `options` and `selected` | `choose(key)` for each option |
| `widgets.Editor` | `values`, `dirty_sections` and `issues` | `edit(key)`, `save()`, `back()` or `render(footer=...)` |
| `widgets.Wizard` | `steps`, `current`, live `answers` and `answered` | `primary()`, `back()`, `goto(key)`, `finish()` or `render(footer=...)` |
| `widgets.SearchPicker` | `query`, `complete` and `full` | `picks()`, `search(label)`, `results()` and `feedback()` |
| `widgets.Menu` | `path`, `current`, child `entries` and `content` | `open(key)`, `destinations()`, `back()`, `home()` and `close()` |
| `widgets.Agreement` | `approved` and `resolved` | `participants()`, `progress()`, `approve()` and `withdraw()` |
| `widgets.RankedList`, `widgets.SourceRankedList` | `total` and the numbered `rows` | `controls` for the source list's `footer()` and `feedback()` |

`widgets.Roster` is a plain view of a placement: call `section(slot)`, `join(slot)` and
`waitlist()` where you want them, or `render()` for all of them.

Use these builders for machine actions. They preserve key scopes, form
prefill and route encoding. A `RouteDriver` layout must use routable
content throughout. Keep mounted components and callbacks such as the
Cancel button above in mounted layouts.

- The [account workspace](../../squid/bot/accounts/workspace.py) builds its tabs
  once and reads the current account when it renders them, so the selected tab
  survives a change of account. Programmatic `focus(key)` is silent.
- Bot screens ask before a change with [`Confirmation`](../../squid/bot/frame.py),
  which holds one pending decision. Bind the expected revision when asking and
  check authority again at the write. For a private challenge before an action,
  use `widgets.guards.confirm`.
- An editor offers Save for a dirty draft in explicit commit mode. Issues
  disable it. An open nested section offers Back. Absent controls return
  `None` and an action row omits them.
- On a wizard's Review, `current` is `None`. `primary()` covers both forms and
  Finish. Finish requires answers to all live forms. Hidden branches keep their
  answers.

## Share a selection

Keep an `widgets.Selection` or use `picker.selection` from `widgets.SearchPicker`.
For example, a row of shortcuts can edit the same ordered picks as a menu.

```python
def shortcuts(self, items):
    controls = self.picker.selection.controls(items, revision=lambda: self.results_version)
    return ui.actions(
        *(ui.action(item.name, controls.toggle(key), key=key) for key, item in controls.visible.items()),
        key="shortcuts",
        overflow="menu",
    )
```

For a controlled `ui.choices` menu, pass `selection=controls.selected` and
`on_change=controls.change`. Take minimum and maximum from `controls.bounds`
and omit the menu at zero capacity. A change replaces visible picks and
keeps picks on other pages. A single selection replaces globally.
`add` accumulates menu results, `remove(key)` drops a pick and
`replace(key)` swaps one in place from a single-choice menu.

Change the revision when the query, order or available identities change.
Paging within the same results can keep it. Use `retain=False` for
independent commands such as [choosing a sort order](../../squid/bot/catalogue/search/filters.py).
[MultiChoice](../../packages/squid-ui-widgets/src/squid_ui_widgets/multi_choice.py)
also checks the option window and owns staging, rival groups and validation.

## Browse a collection

Pass `layout=` to `widgets.Browser` to arrange its list and the opened item. `rows()`
gives the list, `detail()` the opened item, `steps()` Previous and Next, and
`back()` returns to the list, or `None` when the screen's navigation places Back.

```python
def layout(view):
    if view.opened is None:
        return view.render()
    return ui.stack(
        view.heading(),
        *view.detail(),
        ui.action_row(*view.steps(), view.back(), key="detail"),
        *view.feedback(),
    )
```

For a custom mounted browser, build `view = session.controls(key="records")`.
Use `feedback()` for loading, retry and removal notices. Once `loaded`
exists, use `open(key)` or `choose` for the overview, `continuation()` to
split the batch and `footer()` for counts. When each row carries its own
controls, draw the rows yourself and pass them to `paginated(*rows, key=...)`. In detail, `focused_item`,
`previous_item` and `next_item` refer to the displayed revision. Navigation
ignores superseded commands. Check `view.current` before your own side effects.

## Pass behavior to a child

Use [`ui.command`](../../packages/squid-ui/README.md#passing-interactions-to-components)
to package admission, concurrency, feedback and recording with a callback.
The child chooses the label, key and placement. To share undo and redo
between a widget and a separate child, give both the same
[history recorder](squid-ui-history.md).
