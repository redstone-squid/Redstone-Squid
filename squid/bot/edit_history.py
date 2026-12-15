"""Present local and saved history in an editor."""

from collections.abc import Awaitable, Callable

import squid_ui as ui
from squid.bot.ui import CHROME, tr
from squid.core.edits.domain import EditCommitUncertainError
from squid.core.errors import DomainError
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target


async def _report(event: ui.HistoryEvent[Request]) -> None:
    result = event.result
    if result.status is ui.runtime.HistoryResultStatus.STALE:
        await event.notice(tr(t"edit-history-stale = The available edits changed. Please try again."))
    elif isinstance(result.error, EditCommitUncertainError):
        await event.notice(result.error.public_text())
    elif isinstance(result.error, DomainError) or result.status is ui.runtime.HistoryResultStatus.CONFLICT:
        await event.notice(tr(t"edit-history-conflict = This edit changed elsewhere or is no longer permitted."))
    elif result.status is ui.runtime.HistoryResultStatus.NEEDS_RECONCILIATION:
        await event.notice(
            tr(t"edit-history-uncertain = The saved result needs checking. Refresh before editing again.")
        )
    elif result.status is ui.runtime.HistoryResultStatus.FAILED:
        await event.notice(tr(t"edit-history-failed = The edit could not be reversed."))


type _Perform = Callable[[ui.runtime.HistoryRequest], Awaitable[ui.runtime.HistoryResult]]


def history_actions(
    stack: ui.History, *, perform: _Perform | None = None, describe: bool = False
) -> tuple[ui.semantic.Action[Request], ...]:
    """Distinguish local and saved edits when a failed refresh leaves both visible."""
    prefix = "local" if perform is None else "edit"
    return ui.history_actions(
        ui.HistoryControls(stack, perform=perform, on_result=_report),
        chrome=CHROME,
        undo_key=f"{prefix}-undo",
        redo_key=f"{prefix}-redo",
        hide_unavailable=True,
        describe=(lambda verb, label: tr(t"edit-history-describe = {verb} “{label}”")) if describe else None,
    )


def history_controls(
    stack: ui.History, *, perform: _Perform | None = None, describe: bool = False
) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
    actions = history_actions(stack, perform=perform, describe=describe)
    key = "edit-history" if perform is None else "saved-edit-history"
    return (ui.actions(*actions, key=key, overflow="menu"),) if actions else ()
