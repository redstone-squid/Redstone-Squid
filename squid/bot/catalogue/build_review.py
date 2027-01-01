"""Edit and review actions for the build shown on a catalogue card."""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.cases_cog import discuss
from squid.bot.catalogue import build
from squid.bot.edit_controller import BoundEdit, EditController
from squid.bot.routes import AppRequest
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.impact import RecordImpact
from squid.bot.utils.permissions import Grants
from squid.core.builds.application.durations import TimeUnit
from squid.core.builds.application.edits import BUILD_STATUS_EDIT
from squid.core.builds.domain import BuildStatus, EditAccess
from squid.core.conversations.reasons import REASONS, ReasonChoice, ReasonUse, suggested_reasons
from squid.core.edits.domain import EditTarget, EditValues
from squid.core.i18n import tr
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_DISCUSS,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
)
from squid_i18n import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target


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
        ui.contribute(build.evidence, self.simulated_timing)

    def simulated_timing(self, view: build.View) -> build.AppNode | None:
        """Show reviewers how long the door took in the simulation."""
        cycle = view.door_cycle
        if (
            cycle is None
            or BUILD_SUBMISSION_APPROVE not in self.grants
            or not (view.timing_disputed or view.build.submission_status is BuildStatus.PENDING)
        ):
            return None
        unit = TimeUnit.for_timings((cycle.opening_time, cycle.closing_time))
        facts: list[Text] = []
        if cycle.opening_time is not None:
            opening = unit.text(cycle.opening_time)
            facts.append(tr(t"build-review-simulated-opening = Simulated opening time: {opening}"))
        if cycle.closing_time is not None:
            closing = unit.text(cycle.closing_time)
            facts.append(tr(t"build-review-simulated-closing = Simulated closing time: {closing}"))
        if not facts:
            return None
        if view.timing_disputed:
            facts.append(
                tr(
                    t"build-review-timing-disputed = This differs from the submitted timing. "
                    t"The simulation can be wrong, so check the build in game."
                )
            )
        return ui.note(Text.join("\n", facts))

    def edit(self, view: build.View) -> Iterator[build.Action]:
        access = view.build.edit_access(self.actor_account_id, may_edit_any=BUILD_SUBMISSION_EDIT in self.grants)
        if access is not EditAccess.NONE:
            yield ui.action(
                tr(t"bot-submission-build-browse-edit = Edit"),
                build_controls.edit_build.bind(build_id=view.id),
            )

    def decisions(self, view: build.View) -> Iterator[build.Action]:
        if view.approved and BUILD_SUBMISSION_REJECT in self.grants:
            if BUILD_SUBMISSION_EDIT in self.grants:
                yield ui.form_trigger(
                    tr(t"build-review-merge = Merge duplicate"),
                    MergeForm().spec(),
                    on_submit=partial(_compare, view.id),
                )
            yield ui.form_trigger(
                tr(t"build-review-take-down = Take down"),
                TakeDownForm().spec(),
                tone=ui.Tone.DANGER,
                on_submit=partial(self._reject, view.id, view.build.revision, take_down=True),
            )
        if view.build.submission_status is not BuildStatus.PENDING:
            return
        if BUILD_SUBMISSION_APPROVE in self.grants:
            yield RecordImpact.review_action(view.id)
            yield ui.action(
                tr(t"bot-submission-build-browse-approve = Approve"),
                partial(self._request, view.id, view.build.revision),
                tone=ui.Tone.SUCCESS,
            )
        if BUILD_SUBMISSION_REJECT in self.grants:
            yield ui.form_trigger(
                tr(t"build-review-ask-changes = Ask for changes"),
                ChangesForm(
                    reasons=suggested_reasons(
                        view.build, has_schematic=view.schematic is not None, timing_disputed=view.timing_disputed
                    )
                ).spec(),
                on_submit=partial(self._request_changes, view.id, view.build.revision),
            )
            yield ui.form_trigger(
                tr(t"bot-submission-build-browse-reject = Reject"),
                RejectForm().spec(),
                tone=ui.Tone.DANGER,
                on_submit=partial(self._reject, view.id, view.build.revision),
            )
        if BUILD_SUBMISSION_DISCUSS in self.grants:
            yield ui.action(tr(t"build-review-discuss = Discuss"), discuss.bind(build_id=view.id))

    async def _request(self, build_id: int, revision: int, _event: ui.ActionEventView) -> None:
        prompt = ui.section(
            ui.paragraph(tr(t"build-review-approve-effect = The build becomes visible in the public catalogue.")),
            title=ui.heading(tr(t"build-review-approve-title = Approve build #{build_id!s}?")),
            accent=ui.Tone.SUCCESS,
        )
        confirm = widgets.DecisionOption(
            "confirm", tr(t"bot-submission-build-browse-approve = Approve"), ui.Tone.SUCCESS
        )
        edit = self.edits.bind(BUILD_STATUS_EDIT, EditTarget.build(build_id), revision)
        self.decision = widgets.Decision[ComponentsV2Target, AppRequest](
            prompt,
            (confirm, widgets.DecisionOption("cancel", tr(t"bot-submission-build-browse-cancel = Cancel"))),
            key="build-review",
        ).build_component(on_decide=partial(self._approve, edit))

    async def _approve(
        self, edit: BoundEdit, event: widgets.TransitionEvent[widgets.DecisionState, AppRequest], choice: str
    ) -> None:
        self.decision = None
        if choice == "cancel" or not await self._confirm(event.source, BUILD_SUBMISSION_APPROVE):
            return
        await self._save(edit, EditValues.of({"submission_status": BuildStatus.APPROVED.value}))

    async def _reject(
        self, build_id: int, revision: int, event: ui.SubmitEvent[AppRequest], *, take_down: bool = False
    ) -> None:
        if not await self._confirm(event, BUILD_SUBMISSION_REJECT):
            return
        form = (TakeDownForm if take_down else RejectForm).from_submission(event)
        values = {
            "submission_status": BuildStatus.REJECTED.value,
            "reasons": [{"code": code} for code in form.reasons or ()],
            "message": form.message or None,
        }
        if take_down:
            values["take_down"] = True
        await self._save(
            self.edits.bind(BUILD_STATUS_EDIT, EditTarget.build(build_id), revision), EditValues.of(values)
        )

    async def _request_changes(self, build_id: int, revision: int, event: ui.SubmitEvent[AppRequest]) -> None:
        if not await self._confirm(event, BUILD_SUBMISSION_REJECT):
            return
        form = ChangesForm.from_submission(event)
        reasons = [ReasonChoice(code=code) for code in form.reasons]
        reviews = event.context.client.current_application().submission_reviews
        await reviews.request_changes(build_id, revision, reasons, form.message or None)
        await self.edits.refresh()
        await event.notice(tr(t"build-review-changes-asked = Asked the author for changes."))

    async def _confirm(self, event: ui.ActionEventView[AppRequest], node: PermissionNode) -> bool:
        if not await self.grants.confirm(event, node):
            return False
        if self.actor_account_id is None:
            await ensure_account(event.context)
            return await self.grants.confirm(event, node)
        return True

    @staticmethod
    async def _save(edit: BoundEdit, values: EditValues) -> None:
        await edit.save(values, tr(t"build-review-state-updated = Build review state updated."))


async def _compare(keep: int, event: ui.SubmitEvent[AppRequest]) -> None:
    duplicate = MergeForm.from_submission(event).duplicate
    request = event.context
    await request.client.ui_router.dispatch(request, f"/review/{duplicate}/into/{keep}")


@dataclass(frozen=True, slots=True)
class HolderReview:
    """Merge or take down the published build that holds a record, without opening its card."""

    grants: Grants

    def actions(self, build_id: int) -> Iterator[build.Action]:
        if BUILD_SUBMISSION_REJECT not in self.grants:
            return
        if BUILD_SUBMISSION_EDIT in self.grants:
            yield ui.form_trigger(
                tr(t"record-holder-merge = Merge duplicate of #{build_id!s}"),
                MergeForm().spec(),
                on_submit=partial(_compare, build_id),
            )
        yield ui.form_trigger(
            tr(t"record-holder-take-down = Take down #{build_id!s}"),
            TakeDownForm().spec(),
            tone=ui.Tone.DANGER,
            on_submit=partial(self._take_down, build_id),
        )

    async def _take_down(self, build_id: int, event: ui.SubmitEvent[AppRequest]) -> None:
        if not await self.grants.confirm(event, BUILD_SUBMISSION_REJECT):
            return
        form = TakeDownForm.from_submission(event)
        request = event.context
        await ensure_account(request)
        actor = await request.client.actors.resolve(request, refresh=True)
        await request.client.application_for(actor).catalogue_reports.take_down(
            build_id, [ReasonChoice(code=code) for code in form.reasons or ()], form.message or None
        )
        await event.notice(
            tr(t"report-inbox-taken-down = Taken down. Its maintainers were told, and its reports are closed.")
        )


def _reason_options(use: ReasonUse) -> tuple[ui.forms.ChoiceOption[str], ...]:
    return tuple(
        ui.forms.ChoiceOption(reason.code, reason.title, reason.code)
        for reason in REASONS.values()
        if use in reason.uses and reason.offered
    )


_MESSAGE = ui.forms.TextAreaField(
    label=tr(t"build-review-message = Message to the author"),
    required=False,
    maximum=2000,
)


class ChangesForm(ui.forms.Form[AppRequest]):
    title = tr(t"build-review-ask-changes = Ask for changes")
    reasons = ui.forms.MultiChoiceField(
        label=tr(t"build-review-reasons = Reasons"), options=_reason_options(ReasonUse.REQUEST_CHANGES)
    )
    message = _MESSAGE


class RejectForm(ui.forms.Form[AppRequest]):
    title = tr(t"build-review-reject = Reject build")
    reasons = ui.forms.MultiChoiceField(
        label=tr(t"build-review-reasons = Reasons"), options=_reason_options(ReasonUse.REJECT), required=False
    )
    message = _MESSAGE


class TakeDownForm(ui.forms.Form[AppRequest]):
    title = tr(t"build-review-remove = Remove from the public catalogue?")
    reasons = ui.forms.MultiChoiceField(
        label=tr(t"build-review-reasons = Reasons"), options=_reason_options(ReasonUse.TAKE_DOWN), required=False
    )
    message = _MESSAGE


class MergeForm(ui.forms.Form[AppRequest]):
    title = tr(t"build-review-compare = Compare before merging")
    duplicate = ui.forms.IntField(label=tr(t"build-review-duplicate = Other build ID"), minimum=1, maximum=2**31 - 1)
