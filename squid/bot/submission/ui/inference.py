"""Private recovery and explicit category selection for retained inferred candidates."""

from dataclasses import KW_ONLY
from typing import TYPE_CHECKING, Any, override
from uuid import UUID

import squid_ui as ui
from squid.bot.accounts.identity import ensure_account
from squid.bot.catalogue.build_label import BUILD_CATEGORY_EMOJI
from squid.bot.routes import AppContent, AppNode, AppRequest
from squid.bot.submission.ingestion import admit_candidates
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.bot.ui import tr
from squid.core.builds.domain.models import BuildKind
from squid.core.errors import SquidError
from squid.core.submissions.application.inference_runs import InferenceCandidate
from squid.core.submissions.application.inferred_drafts import materialize_candidate
from squid.core.vocabulary import BUILD_KINDS
from squid_i18n import md_tr
from squid_ui.ext.discord import PressEvent, ResponseSpec, Screen

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class InferenceCandidatesScreen(Screen[None, Any, "RedstoneSquid"]):
    """Review retained candidates and choose missing categories before opening a draft."""

    run_id: UUID
    initial_candidates: tuple[InferenceCandidate, ...]
    _: KW_ONLY
    needs_review: bool = False
    """Whether staff still had to review the candidates when the screen opened."""
    finished: bool = True
    """Whether inference had finished when the screen opened."""

    policy = ResponseSpec(audience="personal", timeout=600)
    options = ui.ref()
    selected: UUID | None = ui.state(None)
    category: str | None = ui.state(None)
    opened: str | None = ui.state(None)
    notice: ui.TextLike = ui.state("")
    completed: bool = ui.state(True)
    candidates: tuple[InferenceCandidate, ...] = ui.state(())
    awaiting_review: bool = ui.state(False)

    @override
    def setup(self) -> None:
        self._show(self.initial_candidates)
        self.awaiting_review = self.needs_review
        self.completed = self.finished

    def _show(self, candidates: tuple[InferenceCandidate, ...]) -> None:
        """List the candidates, choosing the only one for the reader."""
        self.candidates = candidates
        self.selected = candidates[0].id if len(candidates) == 1 else None
        self.category = None
        self.opened = None

    @override
    def render(self) -> AppContent:
        current = next((item for item in self.candidates if item.id == self.selected), None)
        return [
            ui.section(
                ui.paragraph(self.notice or self._hint()),
                title=ui.heading(tr(t"inference-candidates-heading = Inferred candidates")),
            ),
            ui.actions(
                ui.action(tr(t"inference-candidates-retry = Retry retained inference"), self._retry),
                self.awaiting_review
                and ui.action(tr(t"inference-candidates-reviewed = Mark reviewed"), self._finish_review),
                overflow="menu",
            ),
            bool(self.candidates)
            and ui.choices(
                *(
                    ui.choice(_candidate_label(index, item), key=item.id)
                    for index, item in enumerate(self.candidates, 1)
                ),
                ref=self.options,
                selection=(self.selected,) if self.selected is not None else (),
                on_change=self._select,
            ).windowed(initial=self.selected),
            current is not None and self._details(current),
            self.opened
            and ui.cluster(
                ui.paragraph(
                    tr(t"inference-candidates-saved = Draft saved. Review its facts and supplied files there.")
                ),
                ui.action_row(
                    ui.action(
                        tr(t"inference-candidates-open-draft = Open draft"),
                        DraftEditorScreen.open.bind(draft_id=UUID(self.opened)),
                    )
                ),
            ).unbreakable(),
        ]

    def _details(self, candidate: InferenceCandidate) -> AppNode:
        """Show the candidate's controls while the page of choices listing it is open."""
        content: AppContent = (
            candidate.spec.category is None
            and ui.choices(
                *(ui.choice(BUILD_KINDS[item], key=item.value, emoji=BUILD_CATEGORY_EMOJI[item]) for item in BuildKind),
                selection=(self.category,) if self.category else (),
                on_change=self._category,
            ),
            ui.actions(
                ui.action(tr(t"inference-candidates-open = Open candidate draft"), self._open),
                overflow="menu",
            ),
        )
        return ui.context(lambda ctx: content if ctx.plan.page[self.options, candidate.id].shown else ())

    def _hint(self) -> ui.TextLike:
        if not self.completed:
            return tr(
                t"inference-candidates-unread = This build-log post couldn't be read yet. "
                t"Retry to read it again as you posted it."
            )
        if not self.candidates:
            submit = self.mention("submit")
            return tr(
                t"inference-candidates-none = No builds were found in this post. Use {submit} to add one yourself."
            )
        return tr(t"inference-candidates-hint = Choose a candidate. Missing facts and file assignments require review.")

    async def _retry(self, event: PressEvent[RedstoneSquid]) -> None:
        event.context.client.command_limits.check(event.context.user.id, cost=4)
        await event.acknowledge()
        actor = await event.context.client.actors.resolve(event.context)
        try:
            application = event.context.client.application_for(actor)
            candidates = await application.submission_inference.resume(self.run_id)
            if candidates is None:
                submit = self.mention("submit")
                self.notice = tr(
                    t"inference-candidates-expired = This recovery has expired. Use {submit} to add the build yourself."
                )
            else:
                self._show(candidates)
                self.completed = True
                await admit_candidates(application, candidates)
                self.notice = (
                    tr(t"inference-candidates-recovered = Retained inference recovered. Open a candidate to continue.")
                    if candidates
                    else ""
                )
        except SquidError as error:
            self.notice = error.public_text()

    async def _finish_review(self, event: PressEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context)
        try:
            await event.context.client.application_for(actor).submission_inference.finish_review(self.run_id)
        except SquidError as error:
            self.notice = error.public_text()
        else:
            self.awaiting_review = False
            self.notice = tr(
                t"inference-candidates-review-finished = Marked reviewed. "
                t"These candidates leave the staff inbox and expire in a week."
            )

    async def _select(self, event: ui.ChoiceEvent[Any, UUID]) -> None:
        self.selected = event.selected[0]
        self.category = None
        self.opened = None

    async def _category(self, event: ui.ChoiceEvent) -> None:
        self.category = event.selected[0]

    async def _open(self, event: PressEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context)
        application = event.context.client.application_for(actor)
        retained = await application.submission_inference.get(self.run_id)
        current = next((item for item in retained.candidates if item.id == self.selected), None)
        if current is None:
            return
        try:
            draft = await materialize_candidate(
                current,
                application.submission_drafts,
                application.submission_forms,
                category=BuildKind(self.category) if self.category else None,
            )
        except SquidError as error:
            self.notice = error.public_text()
        else:
            # Leave a way back to the draft in case its editor fails to open.
            self.opened = str(draft.snapshot.id)
            await DraftEditorScreen.open(event.context, draft_id=draft.snapshot.id)


def _candidate_label(number: int, candidate: InferenceCandidate) -> ui.TextLike:
    if candidate.spec.category is None:
        return md_tr(t"inference-candidate-uncategorized = Candidate {number}: choose a build kind")
    category = BUILD_KINDS[candidate.spec.category]
    return md_tr(t"inference-candidate = Candidate {number}: {category}")


@build_controls.builds.route("/inference/{run_id}/reopen")
async def reopen_inference(request: AppRequest, run_id: UUID) -> InferenceCandidatesScreen | None:
    """Recover candidates for the owner or authorized staff."""
    await ensure_account(request)
    actor = await request.client.actors.resolve(request)
    retained = await request.client.application_for(actor).submission_inference.get(run_id)
    return InferenceCandidatesScreen(
        run_id, retained.candidates, needs_review=retained.awaiting_review, finished=retained.completed
    )
