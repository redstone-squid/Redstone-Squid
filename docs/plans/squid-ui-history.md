# Composable undo and redo

Proposed API for `squid-ui` and `squid-ui-widgets`. The [action ledger](../action-ledger.md)
describes the shipped API.

A poll wizard and its choice editor both change the same answers. A toolbar
can undo either edit without knowing which component made it. Back, Next
and Cancel stay out of history. A saved build uses the same toolbar, but
Undo must go through the editor that serializes saves and checks revisions.

Follow [pagination](navigation.md) by separating ownership, commands and
presentation. The owner chooses what an edit means. It gives a child that
makes edits a recorder and a child that displays them bound controls.
Neither child needs to locate a parent component.

## Choose what to record

| What should Undo restore? | Authoring API | How it detects conflicts |
| --- | --- | --- |
| A whole committed action | `record=self.history` | Cell versions and participant inverses |
| Selected local values | `record=self.answers` | Current values must match the recorded result |
| A saved edit | `history.accept_committed(...)` | The application checks authority and revisions |

Keep `sl.history(limit=20)` per instance and `sl.History()` for an explicitly
shared stack. Keep the short path for a component that owns everything.

```python
sl.actions(
    sl.action("Add one", self.increment, key="add", record=self.history),
    *sl.history_actions(self.history),
    key="counter",
)
```

For any handler taking an action event, both recorders offer
`recording(handler, *, label)`. It returns a callback of the same event type.
A reusable component can receive a recorder or accept an already bound
callback. This works even when the component defines its own event type.

```python
sl.toggle(
    "Public",
    key="public",
    on=self.public,
    on_change=self.history.recording(self.set_public, label="Change visibility"),
)
```

Reserve once when the author's callback runs. A choice rendered as buttons,
a menu or a window of options reaches the same callback after selection
validation. Ignored input reserves nothing. Keep `record=` on actions and
form triggers as shorthand using the control label. A form records the
accepted `on_submit`, including intentional `ACCEPT_AND_MARK` submissions.
Opening it, offering a retry and invoking `on_invalid` leave history alone.

## Give the toolbar commands

Build `sl.HistoryControls[ContextT]` during render. Like `sl.nav.Controls`,
it describes the displayed state and binds operations to that display.
A toolbar can be an ordinary function, inline component or stateful child.

```python
def review_actions(controls: sl.HistoryControls[sd.Request]):
    undo, redo = controls.undo, controls.redo
    return (
        sl.action("Undo mine", undo, key="undo", available=undo.available),
        sl.action("Redo mine", redo, key="redo", available=redo.available),
    )


# Inside ReviewPanel.render, beside Approve
controls = sl.HistoryControls(
    self.history,
    enabled=lambda: not self.room.closed,
    on_result=self.report_review,
)
```

Each direction exposes `label: TextLike | None` for the pending edit and
`available: bool`. It is callable as `await controls.undo(event)` with any
`sl.ActionEvent[ContextT]`. A custom choice handler can dispatch to either
direction without manufacturing a press. Keep labels unresolved until
rendering. Bindings carry no mutable entries, inverse receipts or past events.

- `sl.history_actions(stack_or_controls, *, chrome, undo_key, redo_key,
  hide_unavailable, describe)` builds the usual pair. A bare stack gets
  default controls. Move `enabled`, `perform` and `on_result` onto the binding.
- `on_result(event: sl.HistoryEvent[ContextT])` runs once after a result,
  outside the reversal lock. Recast the invoking event with `direction`
  and `result`, preserving its transaction, placement and response authority.
  This is where ReviewPanel updates its notice and logs completed activity.
- Pass controls directly or declare a role-specific key once, such as
  `draft_tools = sl.ContextKey[sl.HistoryControls[sd.Request]]("draft_tools")`.
  The owner calls `sl.provide(draft_tools, controls)`. A descendant reads
  `sl.use(draft_tools)` in render and binds that value into its handlers.
  The same toolbar placed twice can serve different owners. Local and saved
  edits can appear together, so there is no implicit choice of stack.
  The caller already chooses the layout function. No planner hook is needed.

## Act on the displayed edit

Suppose Undo says “Edit title”. Another message saves a new description
before the press arrives. Undoing the description would surprise the reader.
Calling `history.undo(title_id)` could reach past the new edit and selectively
undo the title. The displayed button should ask the reader to try again.

Capture an opaque stack revision with both directions. Advance it on changes
to membership, order or actionability, including an undo followed by a redo
of the same entry. Reading controls subscribes render to the stack signal.
Keep `can_undo` and `can_redo` as membership queries. A control also requires
an enabled owner and a head that can run. Disable both during reversal and
block a direction awaiting reconciliation. Never skip a blocked entry.

1. Use exclusive dispatch. Before staging writes in the admitting action,
   send the bound `sl.runtime.HistoryRequest` to `perform(request)`. The
   default simply awaits `request.run()`.
2. A [saved editor](../../squid/bot/edit_controller.py) takes its save lock
   before awaiting `request.run()`. Inside the history lock, compare the
   revision and recheck availability. A superseded or disabled request
   returns `HistoryResultStatus.STALE` with no entry. Report it without
   dropping receipts, refreshing saved data or logging an edit.
3. Run the existing fresh reversal transaction. The editor keeps its
   lock through target invalidation and refresh, then returns the result.
   Domain checks still run on every write. Reporting failure cannot roll
   back a completed reversal.

Keep direct `await history.undo()` and `redo()` for callers requesting the
latest entry at execution time. Selective undo stays explicit. A bound
request is local to the running UI and never encoded into a persistent route.
