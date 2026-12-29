"""Keep an open build editor's unsaved changes in storage."""

import logging
from typing import TYPE_CHECKING, override

import anyio

import squid_ui as ui
from squid.core.builds.application.staged_edits import StagedAnswers, StagedBuildEdits
from squid_reactivity.subscriptions import on_change

if TYPE_CHECKING:
    from anyio.abc import TaskStatus

    from squid.bot.submission.ui.build_edit import BuildEditWorkspace

logger = logging.getLogger(__name__)

_WRITE_TIMEOUT_SECONDS = 5


class StagedEditKeeper(ui.ManagedService):
    """Store the workspace's unsaved changes after each edit, and delete them once there are none."""

    _stored: StagedAnswers = ui.state()

    def __init__(
        self, workspace: BuildEditWorkspace, edits: StagedBuildEdits, build_id: int, stored: StagedAnswers
    ) -> None:
        self.workspace = workspace
        self._edits = edits
        self._build_id = build_id
        self._stored = stored

    @property
    def up_to_date(self) -> bool:
        return self._stored == self.workspace.unsaved

    @override
    async def run(self, *, task_status: TaskStatus[None]) -> None:
        changed = anyio.Event()

        def wake(_: StagedAnswers) -> None:
            changed.set()

        with on_change(lambda: self.workspace.unsaved, wake):
            task_status.started()
            try:
                while True:
                    await self._store()
                    await changed.wait()
                    changed = anyio.Event()
            finally:
                # The editor can close before its last change is stored.
                with anyio.CancelScope(shield=True):
                    await self._store()

    async def _store(self) -> None:
        unsaved = self.workspace.unsaved
        if unsaved == self._stored:
            return
        try:
            with anyio.fail_after(_WRITE_TIMEOUT_SECONDS):
                await self._edits.save(self._build_id, unsaved)
        except Exception:
            # The next change, or closing the editor, tries again.
            logger.exception("Could not store the unsaved changes to build %s", self._build_id)
        else:
            self._stored = unsaved
