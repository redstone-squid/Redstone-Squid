"""Edit and review actions for the build shown on a catalogue card."""

from collections.abc import Iterator
from functools import partial
from typing import Literal

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.catalogue import build
from squid.bot.edit_controller import BoundEdit, EditController
from squid.bot.routes import AppRequest
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.impact import RecordImpact
from squid.bot.utils.permissions import Grants
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, build_target
from squid.core.builds.domain import BuildStatus, EditAccess
from squid.core.edits.domain import EditValues
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target

type Verdict = Literal[BuildStatus.APPROVED, BuildStatus.REJECTED]


class BuildReview(ui.Reactive):
    """Keep the confirmation and edit history local to one build card."""

    decision: widgets.ComponentDriver[widgets.DecisionState, ComponentsV2Target, AppRequest] | None = ui.state(
        None, opaque=True
    )

    def __init__(self, edits: EditController, grants: Grants, actor_account_id: int | None) -> None:
        self.edits = edits
        self.grants = grants
        self.actor_account_id = actor_account_id
        ui.contribute(build.review, self.decisions)
        ui.contribute(build.manage, self.edit)

    def edit(self, view: build.View) -> Iterator[build.Action]:
        access = view.build.edit_access(self.actor_account_id, may_edit_any=BUILD_SUBMISSION_EDIT in self.grants)
        if access is not EditAccess.NONE:
            yield ui.routed_action(
                tr(t"bot-submission-build-browse-edit = Edit"),
                build_controls.edit_build.custom_id(build_id=view.id),
                key="edit",
            )

    def decisions(self, view: build.View) -> Iterator[build.Action]:
        if view.build.submission_status is not BuildStatus.PENDING:
            return
        if BUILD_SUBMISSION_APPROVE in self.grants:
            yield RecordImpact.review_action(view.id)
            yield ui.action(
                tr(t"bot-submission-build-browse-approve = Approve"),
                partial(self._request, BuildStatus.APPROVED, view.id, view.build.revision),
                key="approve",
                tone=ui.Tone.SUCCESS,
            )
        if BUILD_SUBMISSION_REJECT in self.grants:
            yield ui.action(
                tr(t"bot-submission-build-browse-reject = Reject"),
                partial(self._request, BuildStatus.REJECTED, view.id, view.build.revision),
                key="reject",
                tone=ui.Tone.DANGER,
            )

    async def _request(self, verdict: Verdict, build_id: int, revision: int, _event: ui.ActionEventView) -> None:
        if verdict is BuildStatus.APPROVED:
            prompt = ui.section(
                ui.paragraph(tr(t"build-review-approve-effect = The build becomes visible in the public catalogue.")),
                title=ui.heading(tr(t"build-review-approve-title = Approve build #{build_id!s}?")),
                accent=ui.Tone.SUCCESS,
            )
            confirm = widgets.DecisionOption(
                "confirm", tr(t"bot-submission-build-browse-approve = Approve"), ui.Tone.SUCCESS
            )
        else:
            prompt = ui.section(
                ui.paragraph(tr(t"build-review-reject-effect = The build is rejected and leaves the catalogue.")),
                title=ui.heading(tr(t"build-review-reject-title = Reject build #{build_id!s}?")),
                accent=ui.Tone.DANGER,
            )
            confirm = widgets.DecisionOption(
                "confirm", tr(t"bot-submission-build-browse-reject = Reject"), ui.Tone.DANGER
            )
        edit = self.edits.bind(BUILD_STATUS_EDIT, build_target(build_id), revision)
        self.decision = widgets.Decision[ComponentsV2Target, AppRequest](
            prompt,
            (confirm, widgets.DecisionOption("cancel", tr(t"bot-submission-build-browse-cancel = Cancel"))),
            key="build-review",
        ).build_component(on_decide=partial(self._decide, verdict, edit))

    async def _decide(
        self,
        verdict: Verdict,
        edit: BoundEdit,
        event: widgets.TransitionEvent[widgets.DecisionState, AppRequest],
        choice: str,
    ) -> None:
        self.decision = None
        if choice == "cancel":
            return
        node = BUILD_SUBMISSION_APPROVE if verdict is BuildStatus.APPROVED else BUILD_SUBMISSION_REJECT
        source = event.source
        if not await self.grants.confirm(source, node):
            return
        if self.actor_account_id is None:
            await ensure_account(source.context)
            if not await self.grants.confirm(source, node):
                return
        message = tr(t"build-review-state-updated = Build review state updated.")
        await edit.save(EditValues.of({"submission_status": verdict.value}), message)
        await source.notice(message)
