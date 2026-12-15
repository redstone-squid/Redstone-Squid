# Reusing widget behavior in custom components

[Pagination](navigation.md) lets a component choose its own layout while
the framework handles page turns. Apply the same rule to the controls below.
Each example describes the intended API. Land each change with a caller
that needs a different layout and make the default widget use the same path.

## 1. Interaction bindings

A component can accept a command and place it on an ordinary control.
The calling screen chooses admission, concurrency, pending feedback and
recording. The component chooses the label, key, appearance and placement.

```python
def toolbar(save: sl.Command[sl.PressEvent]):
    return sl.action_row(sl.action("Save draft", save, key="save"), key="draft")

save = sl.command(self.save, guard=sl.guards.once(), busy=sl.interactions.BusySpec())
```

A command describes an interaction. Forward it to the factory so the host
can check admission before invoking the typed callback. A choice can become
a menu or several buttons. A press can move into an overflow menu. Preserve
each command through those changes and when rebinding a cached layout.
Record only once the accepted input reaches the author. A form's opening
guard stays on the trigger. Its submit callback owns recording.

Keep the frontend context type through widget callbacks. For example,
`TransitionEvent[WizardState, AppRequest].source` should be an
`ActionEvent[AppRequest]` so a poll can complete its screen without a cast.
Keep mounted events out of pure transitions and persistent route data.

## 2. Selecting items

Separate the value being selected from the visible subset. A custom grid
and a standard picker should be able to share the same selection.

- A `Selection[ItemT]` model owns ordered picks, identity, minimum and
  maximum. `selection.controls(visible, ...)` captures the visible identities
  and source revision. It offers a change handler and individual toggle,
  remove and replace commands. Recheck membership and capacity on use.
- Reuse [SelectionWindow](../../packages/squid-ui/src/squid_ui/interactions/choices.py)
  for bounds and replacing only visible picks. Keep the widget's
  [window identity](../../packages/squid-ui-widgets/src/squid_ui_widgets/_option_window.py)
  for delayed input. A page turn alone is safe. A different query, reordered
  options or changed availability invalidates the old input.
- Keep replacement atomic at fixed capacity. [MultiChoice](../../packages/squid-ui-widgets/src/squid_ui_widgets/multi_choice.py)
  owns rival groups, validation and staging. Its Apply commits a valid set.
  [SearchPicker](../../packages/squid-ui-widgets/src/squid_ui_widgets/search_picker.py)
  also needs the command behavior of `sl.choices` with omitted selection.
  Use it for [sort selection](../../squid/bot/catalogue/search/filters.py)
  so choosing an order can leave the picker open without resetting `picked`.

## 3. History and editors

Follow the [history binding design](squid-ui-history.md). An editor can
give the same recorder to its own transitions and to a custom child.
Check that a page turn leaves redo available.

For pure machines, build typed controls from the current state and the
[driver's controls](../../packages/squid-ui-widgets/src/squid_ui_widgets/drivers/contracts.py)
during render. A custom render function receives the same controls as the
default layout. Builders return ordinary semantic controls through that
driver. This preserves nested key scopes and lets a route driver encode
destinations while planning. Do not retain these controls on the machine.

[Editor](../../packages/squid-ui-widgets/src/squid_ui_widgets/editor.py)
should expose values, dirty sections, issues, section openers, Back and
Save together. Save checks validity in the transition as well as displaying
availability. Keep the committed baseline when restoring values. Let the
[profile screen](../../squid/bot/accounts/profile_editor.py) place Save,
Undo, Redo and Cancel together. Cancel discards the screen's draft. The
application owns persistence and the outcome of a failed save.

## 4. Decisions and confirmations

[Decision](../../packages/squid-ui-widgets/src/squid_ui_widgets/decision.py)
can offer `controls.choose(key)` and the selected verdict to an inline
renderer. A late press must acknowledge without repeating the effect.
Use a single pending decision holding the target and expected revision in
[access management](../../squid/bot/access_view.py) and
[starboard](../../squid/bot/starboard/screen.py). Cancellation drops it.
Confirmation rechecks authority and target revisions at the write.

Keep `sp.guards.confirm` for private admission challenges. Those repeat the
original admission checks after approval. An inline decision can instead
replace part of the current screen and show a preview of the pending edit.

## 5. Browsing and navigation

- Give [BrowseSession](../../packages/squid-ui-widgets/src/squid_ui_widgets/browsing.py)
  a `controls(key=...)` method that captures one revision, focused item and
  batch. Expose open, back, previous item, next item, footer, loading feedback,
  retry and the existing pagination continuation. Replace private bindings
  in Browser, SearchPicker and SourceRankedList. Exercise a custom catalogue
  toolbar across split pages, a failed load and a refresh that removes focus.
  Ignore commands against a replaced batch.
- [Tabs](../../packages/squid-ui-widgets/src/squid_ui_widgets/machines/tabs.py)
  can offer the active key, current content and selectors for individual
  tabs or a menu. Keep programmatic focus silent. When the [account
  workspace](../../squid/bot/accounts/workspace.py) rebuilds permission-dependent
  tabs, retain a surviving key or fall back to the first live one.
- [Wizard](../../packages/squid-ui-widgets/src/squid_ui_widgets/machines/wizard.py)
  should expose the current step, live answers, review state and completion
  conditions alongside primary, Back, go-to and Finish controls. Keep
  prefill and branch resolution in the machine. Let the [poll screen](../../squid/bot/voting/poll_wizard.py)
  assemble one row with its own actions. Verify a branch change preserves
  hidden answers and prevents Finish until every live form is answered.
