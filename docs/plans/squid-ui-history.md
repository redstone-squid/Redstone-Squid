# Composable undo and redo

A [poll wizard](../../squid/bot/voting/poll_wizard.py) and a separate
choice editor change the same answers. A single toolbar can undo both
kinds of edits and leave the user on the current step. The parent chooses
what an edit means and gives each child a recorder or a set of controls.

## Choose what to record

Use `ui.history(limit=20)` on a component class for a stack per instance.
Create an `ui.History()` directly to share a stack.

| What should Undo restore? | Recording | Conflict check |
| --- | --- | --- |
| A [whole action](../action-ledger.md) | `record=self.history` | Cell versions and participant inverses |
| Selected local values | A recorder from `project` or `track` | Current values match the recorded result |
| A saved edit | `history.accept_committed(...)` | Application checks authority and revisions |

A stack and a projection both implement `ui.runtime.HistoryRecorder`.
Pass one to `ui.action`, `ui.form_trigger` or a [command](../../packages/squid-ui/README.md#passing-interactions-to-components).
A form records the accepted submission. Opening it or asking the user to
retry leaves history alone. Reserve at most one entry per stack per action.

## Keep navigation out of history

When a title and a selected tab share a state field, read the title and
restore it into the current draft. Set this up once on the parent.

```python
def __init__(self):
    self.titles = self.history.project(
        read=lambda: self.draft.title,
        restore=self.restore_title,
    )


def restore_title(self, title: str) -> None:
    self.draft = replace(self.draft, title=title)
```

Pass `record=self.titles` or call `self.titles.record(event.transaction, "Rename")`
**before** writing. Read stable, comparable values from initialized reactive
fields. Copy mutable data. The recorder compares the initial snapshot with
the final staged value. Only a committed change adds an entry and clears redo.
A failed selector aborts the edit.

Undo checks equality, so changing a value away and back still permits
restoration. A mismatch returns `CONFLICT`. Restore synchronously using
reactive writes. A restore that fails to reproduce the recorded value
rolls back and returns `FAILED`. Use one strategy per field. A projection
cannot update the version expected by a whole-action inverse.

## Track a mounted widget

Attach `track` once to a [component driver](../../packages/squid-ui-widgets/src/squid_ui_widgets/drivers/component.py).
It records transitions and returns a recorder for direct edits from a child.

```python
self.answers = wizard.track(
    self.history,
    label="Edit poll",
    select=lambda state: state.answers,
    restore=wizard.machine.restore_answers,
    enabled=lambda: self.published_url is None and not self.cancelled,
)

# In the choice editor's layout
ui.action("Use choices", self.save_options, key="save-options", record=self.answers)
```

Restoration assigns state directly and skips transition callbacks.
`Wizard.restore_answers` keeps hidden answers. If Review loses a required
answer, the wizard returns to the first unanswered live form.
The [profile editor](../../squid/bot/accounts/profile_editor.py) pairs
`editor.values` with `editor.restore_values` to reload only changed sections
and preserve their committed baselines.

`enabled` limits recording and reversal. The handler still owns permission
checks. Clear the stack when replacing an editor or finishing a draft.
`clear()` immediately invalidates pending recordings. To clear only after a
successful UI action, use `event.transaction.after_commit(lambda _: self.history.clear())`.

## Bind a toolbar

Use `ui.history_actions(self.history)` for the default pair. Build
`ui.HistoryControls` during render for custom buttons, availability,
serialization or feedback.

```python
def render(self):
    controls = ui.HistoryControls(
        self.history,
        enabled=lambda: not self.room.closed,
        on_result=self.report_review,
    )
    return ui.action_row(
        ui.action("Undo mine", controls.undo, key="undo", available=controls.undo.available),
        ui.action("Redo mine", controls.redo, key="redo", available=controls.redo.available),
        key="review",
    )
```

Each direction exposes `label` and `available` and accepts an `ui.ActionEvent`.
A menu can call `await controls.undo(event)` directly. Pass the same binding
to `ui.history_actions(controls, hide_unavailable=True)` to use stock buttons.
`on_result` receives an `ui.HistoryEvent` with the original interaction,
`direction` and `result`. The [review panel](../../squid/bot/showcase/review.py)
logs only applied changes.

A bound request checks the stack revision and eligibility under the history
lock. It returns `STALE` if superseded or disabled. This protects the handler
selected at dispatch. Discord may adopt a newer handler for a visually
identical message. Direct `await history.undo()` and `redo()` always request
the latest entry at execution time.

For a [saved editor](../../squid/bot/edit_controller.py), pass `perform=`
to `HistoryControls`. Acquire the save lock, call `await request.run()` once
before staging UI writes, refresh after an applied reversal and return the
result. Reporting runs after the locks are released. A stale request needs
no refresh. Both directions are disabled during reversal. An uncertain
external write blocks its direction until reconciliation.
