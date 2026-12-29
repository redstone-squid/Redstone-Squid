"""Private recovery and explicit category selection for retained inferred candidates."""

from typing import TYPE_CHECKING, Any, override
from uuid import UUID

import squid_ui as ui
from squid.bot.accounts.identity import ensure_account
from squid.bot.catalogue.build_label import BUILD_CATEGORY_EMOJI
from squid.bot.routes import AppRequest
from squid.bot.submission.ingestion import admit_candidates
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.bot.ui import tr
from squid.core.builds.domain import BuildCategory
from squid.core.errors import SquidError
from squid.core.submissions.application.inference_runs import InferenceCandidate
from squid.core.submissions.application.inferred_drafts import materialize_candidate
from squid_i18n import md_tr
from squid_ui.ext.discord import PressEvent, Request, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class InferenceCandidatesScreen(Screen[None, Any, "RedstoneSquid"]):
    """Review retained candidates and choose missing categories before opening a draft."""

    policy = ResponseSpec(audience="personal", timeout=600)
    selected: str | None = ui.state(None)
    category: str | None = ui.state(None)
    opened: str | None = ui.state(None)
    notice: ui.TextLike = ui.state("")
    completed: bool = ui.state(True)
    candidates: tuple[InferenceCandidate, ...] = ui.state(())
    awaiting_review: bool = ui.state(False)

    def __init__(
        self,
        run_id: UUID,
        candidates: tuple[InferenceCandidate, ...],
        *,
        awaiting_review: bool = False,
        completed: bool = True,
    ) -> None:
        self.run_id = run_id
        self._show(candidates)
        self.awaiting_review = awaiting_review
        self.completed = completed

    def _show(self, candidates: tuple[InferenceCandidate, ...]) -> None:
        """List the candidates, choosing the only one for the reader."""
        self.candidates = candidates
        self.selected = str(candidates[0].id) if len(candidates) == 1 else None
        self.category = None
        self.opened = None

    @override
    def render(self) -> list[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]]]:
        nodes: list[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]]] = [
            ui.section(
                ui.paragraph(self.notice or self._hint()),
                title=ui.heading(tr(t"inference-candidates-heading = Inferred candidates")),
            )
        ]
        recovery = [ui.action(tr(t"inference-candidates-retry = Retry retained inference"), self._retry, key="retry")]
        if self.awaiting_review:
            recovery.append(
                ui.action(tr(t"inference-candidates-reviewed = Mark reviewed"), self._finish_review, key="reviewed")
            )
        nodes.append(ui.actions(*recovery, key="recovery", overflow="menu"))
        if not self.candidates:
            return nodes
        selected = self.selected
        nodes.append(
            ui.choices(
                *(
                    ui.choice(_candidate_label(index, item), key=str(item.id))
                    for index, item in enumerate(self.candidates, 1)
                ),
                key="candidate",
                selection=(selected,) if selected is not None else (),
                on_change=self._select,
            ).windowed(initial=selected)
        )
        current = next((item for item in self.candidates if str(item.id) == self.selected), None)
        details: list[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]]] = []
        if current is not None:
            if current.spec.category is None:
                details.append(
                    ui.choices(
                        *(
                            ui.choice(item.value, key=item.value, emoji=BUILD_CATEGORY_EMOJI[item])
                            for item in BuildCategory
                        ),
                        key="category",
                        selection=(self.category,) if self.category else (),
                        on_change=self._category,
                    )
                )
            details.append(
                ui.actions(
                    ui.action(tr(t"inference-candidates-open = Open candidate draft"), self._open, key="open"),
                    key="actions",
                    overflow="menu",
                )
            )

        def visible_details(
            ctx: ui.LayoutContext,
        ) -> tuple[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]], ...]:
            if selected is None:
                return ()
            locations = ctx.locate(ui.element_ref(ui.semantic.Choice, "candidate", selected))
            return tuple(details) if any(fragment.visible for fragment in locations.fragments) else ()

        nodes.append(ui.context(visible_details, key="candidate-details"))
        if self.opened:
            nodes.append(
                ui.cluster(
                    ui.paragraph(
                        tr(t"inference-candidates-saved = Draft saved. Review its facts and supplied files there.")
                    ),
                    ui.action_row(
                        ui.action(
                            tr(t"inference-candidates-open-draft = Open draft"),
                            DraftEditorScreen.open.bind(draft_id=UUID(self.opened)),
                            key="open-draft",
                        )
                    ),
                ).unbreakable()
            )
        return nodes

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

    async def _select(self, event: ui.ChoiceEvent) -> None:
        self.selected = event.selected[0]
        self.category = None
        self.opened = None

    async def _category(self, event: ui.ChoiceEvent) -> None:
        self.category = event.selected[0]

    async def _open(self, event: PressEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context)
        application = event.context.client.application_for(actor)
        retained = await application.submission_inference.get(self.run_id)
        current = next((item for item in retained.candidates if str(item.id) == self.selected), None)
        if current is None:
            return
        try:
            draft = await materialize_candidate(
                current,
                application.submission_drafts,
                application.submission_forms,
                category=BuildCategory(self.category) if self.category else None,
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
    category = candidate.spec.category.value
    return md_tr(t"inference-candidate = Candidate {number}: {category}")


@build_controls.builds.route("/inference/{run_id}/reopen")
async def reopen_inference(request: AppRequest, run_id: UUID) -> InferenceCandidatesScreen | None:
    """Recover candidates for the owner or authorized staff."""
    await ensure_account(request)
    actor = await request.client.actors.resolve(request)
    retained = await request.client.application_for(actor).submission_inference.get(run_id)
    return InferenceCandidatesScreen(
        run_id, retained.candidates, awaiting_review=retained.awaiting_review, completed=retained.completed
    )
