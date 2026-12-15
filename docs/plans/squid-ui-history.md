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
| Selected local values | `record=self.answers` from `project` or `track` | Current values must match the recorded result |
| A saved edit | `history.accept_committed(...)` | The application checks authority and revisions |

Keep `sl.history(limit=20)` per instance and `sl.History()` for an explicitly
shared stack. Keep the short path for a component that owns everything.

```python
sl.actions(
    sl.action("Add one", self.increment, key="add", record=self.history),
    *sl.history_actions(self.history),
    key="counter",
    overflow="menu",
)
```

Both a stack and a projection implement `sl.runtime.HistoryRecorder`.
Its `record(transaction, label)` reserves one entry on the underlying stack.
`recording(handler, *, label)` returns a callback of the same action event type.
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

## Undo part of a component's state

Suppose a component stores a title and a selected tab in one state field.
Create a recorder during setup. Read the title before the edit and restore
it into whatever tab is open at undo time.

```python
def __init__(self) -> None:
    self.titles = self.history.project(
        read=lambda: self.draft.title,
        restore=self.restore_title,
    )

def restore_title(self, title: str) -> None:
    self.draft = replace(self.draft, title=title)
```

Pass `record=self.titles` to a form trigger or call
`self.titles.record(event.transaction, "Rename")` **before** changing the
title. A whole-action recorder can also be called after a write because
the transaction already has the original cell values.

`read() -> T` returns a stable, comparable snapshot of local reactive values.
Use immutable data or copy mutable values. `restore(value: T) -> None` writes
local state synchronously. Reading it back must produce `value`. An optional
pure `enabled() -> bool` limits recording and reversal to an active editor.
It does not gate the original handler. Keep authorization in that handler.

### Mounted widgets

[`ComponentDriver`](../../packages/squid-ui-widgets/src/squid_ui_widgets/drivers/component.py)
can bind these two operations to `machine_state`. Attach once during setup.
The returned recorder also works for direct edits outside the machine.

```python
self.answers = wizard.track(
    self.history,
    label="Edit poll",
    select=lambda state: state.answers,
    restore=wizard.machine.restore_answers,
    enabled=lambda: self.published_url is None and not self.cancelled,
)

# In render, after editing rows in a separate scratch editor
sl.action(
    "Use choices",
    self._save_options,
    key="save-options",
    record=self.answers,
    available=not self.option_editor.errors(self.option_driver.machine_state),
)
```

`track` adapts `select(state) -> T` and `restore(current, value) -> StateT`
to `project`. The driver records before assigning the transition result.
Undo and redo assign restored state directly, without replaying callbacks.
Leave `on_change`, the action handler and finish processing in their existing
order. Reject a second attachment. A scoped driver shares its parent's
dispatch. A routed driver can compute transitions while planning, so only
its host can record an accepted change. No state machine records in render.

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


# Inside ReviewerPanel.render, beside Approve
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
  default controls. Put `enabled`, `perform` and `on_result` on the binding.
- `on_result(event: sl.HistoryEvent[ContextT])` runs once after a result,
  after both locks are released. Recast the invoking event with `direction`
  and `result`, preserving its transaction, placement and response authority.
  This is where ReviewerPanel updates its notice and logs completed activity.
- Pass controls directly or declare a role-specific key once, such as
  `draft_tools = sl.ContextKey[sl.HistoryControls[sd.Request]]("draft_tools")`.
  The owner calls `sl.provide(draft_tools, controls)`. A descendant reads
  `sl.use(draft_tools)` in render and binds that value into its handlers.
  The same toolbar placed twice can serve different owners. Local and saved
  edits can appear together, so there is no implicit choice of stack.
  The caller already chooses the layout function. No planner hook is needed.

## Act on the edit bound to the handler

Suppose Undo says “Edit title”. Another message saves a new description
before the press arrives. Undoing the description would surprise the reader.
Calling `history.undo(title_id)` could reach past the new edit and selectively
undo the title. The displayed button should ask the reader to try again.

Capture an opaque stack revision with both directions. Advance it on changes
to membership, order or actionability, including an undo followed by a redo
of the same entry. Reading controls subscribes render to the stack signal.
Keep `can_undo` and `can_redo` as membership queries. Also check the
owner's `enabled` predicate and the top entry's eligibility for each control.
Disable both during reversal and notify subscribers on entry and exit.
Allow retries after conflict or local failure. Block a direction awaiting
reconciliation. Never skip a blocked entry.

1. Use exclusive dispatch. Before staging writes in the admitting action,
   send the bound `sl.runtime.HistoryRequest` to `perform(request)`. The
   default simply awaits `request.run()`. A custom implementation calls
   it once and returns its `HistoryResult`.
2. A [saved editor](../../squid/bot/edit_controller.py) takes its save lock
   before awaiting `request.run()`. Inside the history lock, compare the
   revision and recheck availability. A superseded or disabled request
   returns `HistoryResultStatus.STALE` with no entry. Report it without
   dropping receipts, refreshing saved data or logging an edit.
3. Run the existing fresh reversal transaction. The editor keeps its
   lock through target invalidation and refresh, then returns the result.
   Domain checks still run on every write. Reporting failure cannot roll
   back a completed reversal.

The check protects the binding selected at dispatch. Discord can
[adopt new handlers](../../packages/squid-ui-discord/src/squid_ui/ext/discord/messages/publication.py)
without editing a visually identical message. In that case the new binding
is authoritative. Do not promise that two identical labels distinguish edits.

Keep direct `await history.undo()` and `redo()` for callers requesting the
latest entry at execution time. Selective undo stays explicit. A bound
request is local to the running UI and never encoded into a persistent route.

## Implementation and verification

Land these changes in order. Keep the existing
[history tests](../../packages/squid-ui/tests/test_history.py) for version
checks, selective undo, participant failure and uncertain writes.

### 1. Record selected local values

Implement projections in [History](../../packages/squid-ui/src/squid_ui/runtime/histories.py).
Reuse its single reservation per stack and transaction. Reject read-only
or duplicate reservations. Never record the reversal controls themselves.

1. If enabled, capture the initial value under `strong_read()`. Use a fixed
   set of initialized reactive fields. This checks concurrent changes to the
   underlying cells while the handler awaits.
2. Enlist a [transaction participant](../../packages/squid-reactivity/src/squid_reactivity/transactions/_participants.py)
   to recheck eligibility and read the final staged value in `prepare`,
   after the handler finishes. A selector error aborts the edit. The participant
   contributes no inverse to the whole transaction and publishes nothing.
3. Push the prepared pair only in `after_commit`. Skip rollback, equal
   values and undo or redo transactions. Only a new entry clears redo.
   `clear()` invalidates pending recordings even on an empty stack. Check
   for a clear since reservation both before preparing and before pushing.
   Clearing is immediate, so defer a discard that depends on UI success
   until commit. Clear before replacing an editor that its callbacks retain.
4. Reverse synchronously in a fresh transaction. Check eligibility and
   equality with the expected value. A mismatch returns `CONFLICT` without
   writing. Restore, verify the round trip, then move the entry and swap
   values on commit. A broken restore rolls back and returns `FAILED`.
   Keep `NEEDS_RECONCILIATION` for uncertain external operations.

Equality deliberately accepts a value that changed away and back. Use
whole-action recording when intervening writes matter. Restoring a title
cannot rebase a full-cell inverse for that draft. Use one strategy per field.

### 2. Bind handlers and controls

Use [handler composition](../../packages/squid-ui/src/squid_ui/interactions/handlers.py)
for `recording` and the directions' result handlers so frontend selection
and placement survive cached plans and grouped actions. Widen existing
`record` fields to the recorder protocol. Keep one reservation path per
callback. In [Discord dispatch](../../packages/squid-ui-discord/src/squid_ui/ext/discord/messages/dispatch.py),
retain the original recorder for retries before clearing it on the invalid
handler. Exercise this with a mounted form. The direct test helpers bypass
transactions.

Migrate [ReviewerPanel](../../squid/bot/showcase/review.py) and the
[workbench](../../squid/bot/showcase/workbench.py). Check that a closed room
refuses an old command and another reviewer's contribution survives.
Move [saved controls](../../squid/bot/edit_history.py) to the same binding.
In the [controller tests](../../tests/unit/edits/test_controller.py), hold a
bound command across a save. It must leave the new receipt usable.
Keep the [build workspace](../../squid/bot/submission/ui/build_edit.py)
on whole-action history so its staged answers and revision move together.
Preserve separate local and saved keys when refresh fails.

### 3. Migrate mounted editors

- [Poll](../../squid/bot/voting/poll_wizard.py). Use the binding above.
  `Wizard.restore_answers` restores all retained answers, including hidden
  branches. Keep the current step when valid. If it disappears or a
  required answer is missing on Review or while editing from Review,
  open the first unanswered live form (otherwise the first live step)
  and reset review and completion flags.
  Check Undo from Review after submitting settings. The poll summary reads
  both answers. Also check that Use choices adds one entry and undo keeps
  the scratch editor closed. Publishing ends local history.
- [Profile](../../squid/bot/accounts/profile_editor.py). Use `select=editor.values`
  and `restore=editor.restore_values`. [Editor](../../packages/squid-ui-widgets/src/squid_ui_widgets/editor.py)
  reloads only changed sections by key. Keep the page, open section,
  unchanged nested controls and each committed baseline. Verify dirty
  sections across undo and save. Remove `track_local_edits` and its private
  reversal code once both editors use the driver.
