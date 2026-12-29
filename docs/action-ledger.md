# Undo and transaction diagnostics

For a button that changes local UI state, record its action in a
[`History`](../packages/squid-ui/src/squid_ui/runtime/histories.py). For a
change already saved to PostgreSQL, keep the receipt from the
[edit handler](edits.md#undo-a-saved-edit). To investigate what committed,
open [DevTools](#inspect-an-action).

## Add Undo and Redo to a component

```python
import squid_ui as ui


class Counter(ui.Component):
    history = ui.runtime.history(limit=20)
    count: int = ui.state(0)

    async def increment(self, event: ui.PressEvent) -> None:
        self.count += 1

    def render(self) -> ui.LayoutNode:
        return ui.section(
            ui.paragraph(str(self.count)),
            ui.actions(
                ui.action("Add one", self.increment, key="add", record=self.history),
                *ui.history_actions(self.history),
                key="controls",
                overflow="menu",
            ),
        )
```

`record=` captures the whole successful transaction. A failed action adds
nothing. A new entry clears redo and evicts the oldest entry above the limit.
Buttons and form triggers use their caption as the edit label by default.
To name a submission independently, use
`ui.form_trigger("Edit", Rename(), key="edit", record=ui.Recording(self.history, "Rename"))`.
A [command](../packages/squid-ui/README.md#passing-interactions-to-components)
always needs an explicit edit label when recorded, as in
`ui.command(self.rename, record=ui.Recording(self.history, "Rename"))`.

`ui.history_actions` disables unavailable buttons by default. Pass
`hide_unavailable=True` to omit them or `describe` to label the edit.
Edit screens share [`history_actions`](../squid/bot/edit_history.py), which passes
`ui.HistoryControls(stack, on_result=_report)` to receive the result. See
[composable undo and redo](plans/squid-ui-history.md) for custom toolbars and
recording just the values an editor changes.

## Understand a conflict

Undo starts a new transaction. For each recorded field it expects the
version the action wrote. If another editor changed the same field, undo
returns `HistoryResultStatus.CONFLICT` and leaves all fields intact. Check
`result.conflict` or remove the entry with `history.delete_conflicted()`.
Changes elsewhere survive. Redo reverses the changes undo actually made.

Ordinary [reactive transactions](../packages/squid-reactivity/README.md#transactions)
check fields they both read and write. A decision can also depend on a
field it only reads. For example, another task might change the vote count
while this action waits. Use `strong_read()` to make the count a condition
of publishing the decision.

```python
from squid_reactivity.transactions import strong_read, transaction

with transaction("Accept vote"), strong_read():
    if panel.votes < 10:
        await confirm()
        panel.accepted = True
```

If `panel.votes` changes while waiting, the transaction raises
`ReactiveConflictError` on exit and discards `panel.accepted`. An external
effect of `confirm()` would still stand.

### Replicated state

A replicated document can merge remote edits and still invalidate a local
decision based on an earlier version. The same read checks apply when a
remote import changes the document.

Undo can preserve independent contributions. If one replica adds two
votes and another adds three, undoing the first addition leaves three.
Tagged sets likewise remove just the recorded addition. A superseded
replacement or move can block the whole undo, including local changes
in the same action. See [the replication examples](../packages/squid-replication/README.md)
for backend setup, history leases and compaction.

### Saved application changes

Use `history.record_operation(tx, label, operation)` when the entry belongs
to the current UI transaction. For a confirmed external commit, call
`history.accept_committed(label, operation, operation_id=...)` immediately
so a later UI rollback cannot lose the receipt.

The operation checks authorization and revisions, performs the reversal
and returns its inverse. If the result is uncertain, history blocks retries.
After checking the outcome, call `settle_reversal(transaction_id, inverse=...)`
with the committed inverse, or `None` if no write occurred. An editor can
also discard the affected receipts and reload.

## Inspect an action

In development mode, the [bot owner](../squid/bot/devtools_cog.py) can open
`/dev ui` and select **Activity**. Look for the action name, outcome, cause,
conflicting field and number of checks. To capture the checked versions
locally, wrap the action in [`observe_events`](../packages/squid-reactivity/src/squid_reactivity/transactions/_events.py).

```python
from squid_reactivity import transaction
from squid_reactivity.diagnostics import EventLedger, observe_events

counter = Counter()
ledger = EventLedger(limit=10)
with observe_events(ledger, include_validation=True):
    with transaction("Add one"):
        counter.count += 1

result = ledger.results[-1]
print(result.terminal, result.changes, result.validation)
```

The ledger keeps bounded summaries with counts in place of field values.
A live `TransactionCommit` may retain owners and inverse handles. Keep it
out of persistent logs. Commit sequence numbers order work on one thread.

## Implement a transaction participant

The [transaction engine](../packages/squid-reactivity/src/squid_reactivity/transactions/_engine.py)
runs validation and publication synchronously on the owning thread. Keep
network and storage I/O outside this step.

1. `prepare` reads staged values after version checks. It cannot write or
   enlist another participant. Failure before publication aborts participants
   in reverse order and emits a `TransactionRollback`.
2. The engine publishes field changes before calling `apply`. An exception
   here raises `FrameworkIntegrityError` and marks the commit as damaged.
   Do all fallible work in advance.
3. The engine notifies owners, finalizes participants and delivers the
   outcome. Result callbacks run after the transaction closes. For recovery,
   start a new transaction with `caused_by=rollback.context` inside
   `after_rollback`. Hooks must be synchronous.
