"""Save edits from an open editor and let the user undo and redo them. See docs/edits.md."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import squid_ui as ui
from squid.bot.edit_history import history_actions
from squid.core.actors import Actor
from squid.core.edits.domain import (
    EditCommand,
    EditCommitUncertainError,
    EditReceipt,
    EditResult,
    EditTarget,
    EditValues,
    Revision,
)
from squid.core.i18n import tr
from squid_reactivity import ReactiveWriteError, Signal, current_transaction
from squid_ui.content.text import TextLike
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid
    from squid.runtime import BotApplication

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _SavedEdit:
    """Replay the original receipt against this editor's latest revisions."""

    controller: EditController
    receipt: EditReceipt
    redo: bool = False

    async def reverse(self) -> _SavedEdit:
        expected = tuple(
            Revision(version.target, self.controller._heads[version.target]) for version in self.receipt.revisions
        )
        command = self.receipt.redo(expected) if self.redo else self.receipt.undo(expected)
        result = await self.controller._write(command)
        self.controller._accept(result)
        return _SavedEdit(self.controller, self.receipt, not self.redo)


@dataclass(frozen=True, slots=True)
class BoundEdit:
    """A command binding pinned to the revision displayed when an editor opens."""

    controller: EditController
    kind: str
    expected: tuple[Revision, ...]

    def writer[PatchT](
        self, encode: Callable[[PatchT], EditValues], label: TextLike
    ) -> Callable[[PatchT], Awaitable[None]]:
        async def save_patch(patch: PatchT) -> None:
            await self.save(encode(patch), label)

        return save_patch

    async def save(self, values: EditValues, label: TextLike) -> EditResult:
        return await self.controller.execute(EditCommand(self.kind, self.expected, values), label)


class EditController:
    """Save one open editor's edits and keep its undo and redo history.

    Session history is a stack of saved edits. Undo writes an entry's values from
    before the edit, and redo writes its new values again. Both expect the revision
    this controller last saw for each target, so they fail with a conflict instead
    of overwriting a change made elsewhere.

    History only covers an unbroken run of this controller's own changes. Entries
    for a target are dropped when:

    - a save expected a revision other than the last one this controller saw, so
      the record changed elsewhere and undoing older entries would overwrite that;
    - an undo or redo fails, since retrying it would fail the same way;
    - a save cannot be undone (`final`), or its commit result is unknown;
    - the owning screen calls `forget`, for example after submitting a draft.

    `refresh` reloads what the screen shows after each save. Pass a resource's `reload` to
    let the region it renders offer Retry; `refresh_controls` is for other screens.
    """

    def __init__(
        self,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        refresh: Callable[[], Awaitable[object]],
        *,
        limit: int = 20,
    ) -> None:
        self._client = client
        self._actor = actor
        self._refresh = refresh
        self._history = ui.runtime.History(limit=limit)
        self._heads: dict[EditTarget, int] = {}
        self._lock = asyncio.Lock()
        self._refresh_failed = False
        self._signal = Signal()

    async def application(self) -> BotApplication:
        """Open the application acting as this editor's actor, for a read or write."""
        return self._client.application_for(await self._actor())

    def bind(self, kind: str, target: EditTarget, revision: int) -> BoundEdit:
        """Capture a displayed revision; later refreshes never rebase this binding."""
        return BoundEdit(self, kind, (Revision(target, revision),))

    def bind_many(self, kind: str, expected: tuple[Revision, ...]) -> BoundEdit:
        return BoundEdit(self, kind, expected)

    @property
    def undoable(self) -> tuple[ui.runtime.HistoryEntry, ...]:
        """Saved edits that undo can reverse, oldest first."""
        return self._history.entries

    @property
    def redoable(self) -> tuple[ui.runtime.HistoryEntry, ...]:
        """Undone edits that redo can apply again, the next one last."""
        return self._history.redoable

    @property
    def refresh_failed(self) -> bool:
        self._signal.track()
        return self._refresh_failed

    async def execute(self, command: EditCommand, label: TextLike) -> EditResult:
        """Save an edit and add it to history if it changed anything and can be undone."""
        _require_writable_action()
        async with self._lock:
            changed_elsewhere = [
                version.target.identity
                for version in command.expected
                if (known := self._heads.get(version.target)) is not None
                and not (isinstance(version, Revision) and version.value == known)
            ]
            try:
                result = await self._write(command)
            except EditCommitUncertainError:
                self.forget(version.target.identity for version in command.expected)
                await self.refresh()
                raise
            if result.replayed:
                await self.refresh()
                return result
            self.forget(changed_elsewhere)
            receipt = result.receipt
            if receipt is not None and result.outcome.changed:
                if receipt.final:
                    self.forget(receipt.targets)
                else:
                    self._history.accept_committed(
                        label,
                        _SavedEdit(self, receipt),
                        operation_id=receipt.command.operation_id,
                        targets=receipt.targets,
                    )
            self._accept(result)
            await self.refresh()
            return result

    async def _write(self, command: EditCommand) -> EditResult:
        application = None
        try:
            application = await self.application()
            return await application.edits.execute(command)
        except asyncio.CancelledError:
            # A write may have committed. For reversals, History also marks an
            # interrupted attempt uncertain even if actor lookup was cancelled.
            if application is not None or command.purpose != "edit":
                self.forget(version.target.identity for version in command.expected)
                self._refresh_failed = True
                self._signal.notify()
            raise

    async def undo(self) -> ui.runtime.HistoryEntry | None:
        return (await self._step("undo")).unwrap()

    async def redo(self) -> ui.runtime.HistoryEntry | None:
        return (await self._step("redo")).unwrap()

    async def _step(self, request: ui.runtime.HistoryRequest | Literal["undo", "redo"]) -> ui.runtime.HistoryResult:
        _require_writable_action()
        async with self._lock:
            if isinstance(request, ui.runtime.HistoryRequest):
                result = await request.run()
            else:
                result = await self._history.redo() if request == "redo" else await self._history.undo()
            if result.entry is None:
                return result
            if not result.applied:
                self.forget(result.entry.targets)
            await self.refresh()
            return result

    def _accept(self, result: EditResult) -> None:
        for version in result.outcome.revisions:
            self._heads[version.target] = version.value

    def forget(self, targets: Iterable[str]) -> None:
        """Drop history entries for these target identities, such as `"draft:<uuid>"`."""
        identities = frozenset(targets)
        if not identities:
            return
        self._history.discard_targets(identities)
        self._heads = {target: value for target, value in self._heads.items() if target.identity not in identities}

    async def refresh(self) -> None:
        try:
            loaded = await self._refresh()
        except asyncio.CancelledError:
            self._refresh_failed = True
            raise
        except Exception:
            self._refresh_failed = True
            logger.warning("Committed edit retained; editor refresh failed", exc_info=True)
        else:
            self._refresh_failed = False
            if isinstance(loaded, ui.resources.Failed):
                # The region showing the resource offers Retry.
                logger.warning("Committed edit retained; editor refresh failed", exc_info=loaded.error)
        finally:
            self._signal.notify()

    def actions(self) -> tuple[ui.semantic.Action[Request], ...]:
        """Undo and Redo, then Refresh saved values when the last reload failed.

        Undo and Redo stay in place, disabled while there is nothing to reverse.
        """
        return (
            *history_actions(self._history, perform=self._step, describe=self.refresh_failed),
            *self._refresh_action(),
        )

    def controls(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        """`actions` as a row of their own."""
        return (ui.actions(*self.actions(), key="saved-edit-history", overflow="menu"),)

    def refresh_controls(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        """Render a refresh button if reloading saved values after a save failed.

        Settings screens use this without Undo and Redo, because using a toggle or form again
        reverses it. They still need the button: until a reload succeeds, the screen shows the
        values from before the save.
        """
        refresh = self._refresh_action()
        return (ui.actions(*refresh, key="edit-refresh", overflow="menu"),) if refresh else ()

    def _refresh_action(self) -> tuple[ui.semantic.Action[Request], ...]:
        if not self.refresh_failed:
            return ()

        async def refresh(event: ui.PressEvent) -> None:
            await self.refresh()

        return (ui.action(tr(t"edits-refresh = Refresh saved values"), refresh, key="refresh-saved"),)


def _require_writable_action() -> None:
    current = current_transaction()
    if current is not None and current.readonly:
        message = "An edit requires a writable UI action"
        raise ReactiveWriteError(message)
