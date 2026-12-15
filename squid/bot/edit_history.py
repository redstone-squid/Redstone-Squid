"""History controls and reversible values for unsaved widget editors."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.ui import CHROME, tr
from squid.core.edits.domain import EditCommitUncertainError
from squid.core.errors import DomainError
from squid_reactivity import ReactiveConflictError
from squid_reactivity.transactions import ConflictDetail, Transaction
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.runtime import ReversibleOperation


@dataclass(frozen=True, slots=True)
class _LocalEdit[ValueT]:
    """Restore unsaved widget values while respecting the editor's current state."""

    target: str
    expected: ValueT
    replacement: ValueT
    authorize: Callable[[], Awaitable[bool]]
    replace: Callable[[ValueT, ValueT], Awaitable[bool]]

    async def reverse(self) -> ReversibleOperation:
        if not await self.authorize():
            raise ReactiveConflictError(ConflictDetail(self.target, 0, 1), "Permission to edit was revoked")
        if not await self.replace(self.expected, self.replacement):
            raise ReactiveConflictError(ConflictDetail(self.target, 0, 1), "The saved value changed elsewhere")
        return _LocalEdit(self.target, self.replacement, self.expected, self.authorize, self.replace)


def _record_local_edit[ValueT](
    stack: sl.runtime.History,
    transaction: Transaction,
    label: sl.TextLike,
    before: ValueT,
    after: ValueT,
    *,
    target: str,
    authorize: Callable[[], Awaitable[bool]],
    replace: Callable[[ValueT, ValueT], Awaitable[bool]],
) -> None:
    """Capture widget values after a local transition."""
    if before != after:
        stack.record_operation(transaction, label, _LocalEdit(target, after, before, authorize, replace))


async def _report(event: sd.PressEvent, direction: str, result: sl.runtime.HistoryResult) -> None:
    if isinstance(result.error, EditCommitUncertainError):
        await event.notice(result.error.public_text())
    elif isinstance(result.error, DomainError) or result.status is sl.runtime.HistoryResultStatus.CONFLICT:
        await event.notice(tr(t"edit-history-conflict = This edit changed elsewhere or is no longer permitted."))
    elif result.status is sl.runtime.HistoryResultStatus.NEEDS_RECONCILIATION:
        await event.notice(
            tr(t"edit-history-uncertain = The saved result needs checking. Refresh before editing again.")
        )
    elif result.status is sl.runtime.HistoryResultStatus.FAILED:
        await event.notice(tr(t"edit-history-failed = The edit could not be reversed."))


type _Perform = Callable[[Literal["undo", "redo"]], Awaitable[sl.runtime.HistoryResult]]


def history_actions(
    stack: sl.History, *, perform: _Perform | None = None, describe: bool = False
) -> tuple[sl.semantic.Action[sd.Request], ...]:
    """Distinguish local and saved edits when a failed refresh leaves both visible."""
    prefix = "local" if perform is None else "edit"
    return sl.history_actions(
        stack,
        chrome=CHROME,
        undo_key=f"{prefix}-undo",
        redo_key=f"{prefix}-redo",
        hide_unavailable=True,
        perform=perform,
        on_result=_report,
        describe=(lambda verb, label: tr(t"edit-history-describe = {verb} “{label}”")) if describe else None,
    )


def history_controls(
    stack: sl.History, *, perform: _Perform | None = None, describe: bool = False
) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request], ...]:
    actions = history_actions(stack, perform=perform, describe=describe)
    key = "edit-history" if perform is None else "saved-edit-history"
    return (sl.actions(*actions, key=key, overflow="menu"),) if actions else ()


def track_local_edits[StateT, ValueT](
    stack: sl.runtime.History,
    driver: sp.ComponentDriver[StateT, ComponentsV2Target, sd.Request],
    label: sl.TextLike,
    *,
    select: Callable[[StateT], ValueT],
    restore: Callable[[StateT, ValueT], StateT],
    enabled: Callable[[], bool],
) -> None:
    """Retain widget values while leaving its navigation state outside history."""
    original = driver.on_change

    async def allowed() -> bool:
        return enabled()

    async def replace_values(expected: ValueT, replacement: ValueT) -> bool:
        if select(driver.machine_state) != expected:
            return False
        driver.machine_state = restore(driver.machine_state, replacement)
        return True

    async def changed(event: sp.TransitionEvent[StateT, sd.Request]) -> None:
        if original is not None:
            await original(event)
        if enabled():
            _record_local_edit(
                stack,
                event.source.transaction,
                label,
                select(event.previous),
                select(event.state),
                target="local-editor",
                authorize=allowed,
                replace=replace_values,
            )

    driver.on_change = changed
