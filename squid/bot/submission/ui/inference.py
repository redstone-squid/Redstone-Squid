"""Private recovery and explicit category selection for retained inferred candidates."""

from typing import TYPE_CHECKING, Any, override
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.routes import AppRequest
from squid.bot.submission.ingestion import admit_candidates
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.drafts import DraftEditorScreen
from squid.bot.ui import tr
from squid.core.actors import ActingContext
from squid.core.builds.domain import BuildCategory
from squid.core.errors import SquidError
from squid.core.submissions.application.inference_runs import InferenceCandidate
from squid.core.submissions.application.inferred_drafts import materialize_candidate
from squid.runtime import BotApplication
from squid_i18n import md_tr
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.selectors import select

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class InferenceCandidatesScreen(sd.Screen[None, Any, "RedstoneSquid"]):
    """Review retained candidates and choose missing categories before opening a draft."""

    policy = sd.ResponseSpec(audience="personal", timeout=600)
    selected: str | None = sl.state(None)
    category: str | None = sl.state(None)
    opened: str | None = sl.state(None)
    notice: sl.TextLike = sl.state("")

    def __init__(
        self,
        services: BotApplication,
        run_id: UUID,
        candidates: tuple[InferenceCandidate, ...],
        *,
        awaiting_review: bool = False,
    ) -> None:
        self.services = services
        self.run_id = run_id
        self.candidates = candidates
        self.awaiting_review = awaiting_review

    @override
    def render(self) -> list[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]]:
        nodes: list[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]] = [
            sl.section(
                sl.paragraph(
                    self.notice
                    or tr(
                        t"inference-candidates-hint = Choose a candidate. Missing facts and file assignments "
                        t"require review."
                    )
                ),
                title=sl.heading(tr(t"inference-candidates-heading = Inferred candidates")),
            )
        ]
        recovery = [sl.action(tr(t"inference-candidates-retry = Retry retained inference"), self._retry, key="retry")]
        if self.awaiting_review:
            recovery.append(
                sl.action(tr(t"inference-candidates-reviewed = Mark reviewed"), self._finish_review, key="reviewed")
            )
        nodes.append(sl.actions(*recovery, key="recovery", overflow="menu"))
        if not self.candidates:
            nodes.append(
                sl.note(
                    tr(
                        t"inference-candidates-empty = No retained candidates are available yet. "
                        t"Reopen this run to refresh."
                    )
                )
            )
            return nodes
        candidates = self.candidates
        selected = self.selected
        windows: list[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]] = []
        for start in range(0, len(candidates), 25):
            shown = candidates[start : start + 25]
            windows.append(
                sl.choices(
                    *(
                        sl.choice(_candidate_label(index, item), key=str(item.id))
                        for index, item in enumerate(shown, start + 1)
                    ),
                    key=f"candidate-{start}",
                    selection=(selected,)
                    if selected is not None and any(str(item.id) == selected for item in shown)
                    else (),
                    on_change=self._select,
                ).unbreakable()
            )
        nodes.append(sl.paginated(*windows, key="candidates", title=""))
        current = next((item for item in self.candidates if str(item.id) == self.selected), None)
        details: list[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]] = []
        if current is not None:
            if current.spec.category is None:
                details.append(
                    sl.choices(
                        *(sl.choice(item.value, key=item.value) for item in BuildCategory),
                        key="category",
                        selection=(self.category,) if self.category else (),
                        on_change=self._category,
                    )
                )
            details.append(
                sl.actions(
                    sl.action(tr(t"inference-candidates-open = Open candidate draft"), self._open, key="open"),
                    key="actions",
                    overflow="menu",
                )
            )

        def visible_details(
            ctx: sl.LayoutContext,
        ) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]], ...]:
            visible = ctx.visible.query(select(sl.semantic.Choices)).all()
            return (
                tuple(details)
                if selected is not None
                and any(choice.key == selected for match in visible for choice in match.node.choices)
                else ()
            )

        nodes.append(sl.context(visible_details, key="candidate-details"))
        if self.opened:
            nodes.append(
                sl.cluster(
                    sl.paragraph(
                        tr(t"inference-candidates-saved = Draft saved. Open it to review facts and supplied files.")
                    ),
                    sl.action_row(
                        sl.routed_action(
                            tr(t"inference-candidates-open-draft = Open draft"),
                            DraftEditorScreen.open_draft.custom_id(draft_id=UUID(self.opened)),
                            key="open-draft",
                        )
                    ),
                ).unbreakable()
            )
        return nodes

    async def _retry(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        event.context.client.command_limits.check(event.context.user.id, cost=4)
        await event.acknowledge()
        actor = await event.context.client.actors.resolve(event.context)
        try:
            candidates = await self.services.submission_inference.resume(
                self.run_id, context=ActingContext.for_actor(actor)
            )
            if candidates is not None:
                self.candidates = candidates
                await admit_candidates(self.services, candidates, actor=actor)
                self.notice = tr(
                    t"inference-candidates-recovered = Retained inference recovered. Open a candidate to continue."
                )
        except SquidError as error:
            self.notice = error.public_text()

    async def _finish_review(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context)
        try:
            await self.services.submission_inference.finish_review(self.run_id, context=ActingContext.for_actor(actor))
        except SquidError as error:
            self.notice = error.public_text()
        else:
            self.awaiting_review = False
            self.notice = tr(
                t"inference-candidates-review-finished = Marked reviewed. "
                t"These candidates leave the staff inbox and expire in a week."
            )

    async def _select(self, event: sl.ChoiceEvent) -> None:
        self.selected = event.selected[0]
        self.category = None
        self.opened = None

    async def _category(self, event: sl.ChoiceEvent) -> None:
        self.category = event.selected[0]

    async def _open(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context)
        retained = await self.services.submission_inference.get(self.run_id, context=ActingContext.for_actor(actor))
        current = next((item for item in retained.candidates if str(item.id) == self.selected), None)
        if current is None:
            return
        try:
            draft = await materialize_candidate(
                current,
                self.services.submission_drafts,
                self.services.submission_forms,
                category=BuildCategory(self.category) if self.category else None,
                actor=actor,
            )
        except SquidError as error:
            self.notice = error.public_text()
        else:
            self.opened = str(draft.snapshot.id)


def _candidate_label(number: int, candidate: InferenceCandidate) -> sl.TextLike:
    if candidate.spec.category is None:
        return md_tr(t"inference-candidate-uncategorized = Candidate {number}: choose a category")
    category = candidate.spec.category.value
    return md_tr(t"inference-candidate = Candidate {number}: {category}")


@build_controls.builds.route("/inference/{run_id}/reopen")
async def reopen_inference(request: AppRequest, run_id: UUID) -> InferenceCandidatesScreen | None:
    """Recover candidates for the owner or authorized staff."""
    await ensure_account(request, request.client.services.accounts)
    actor = await request.client.actors.resolve(request)
    retained = await request.client.services.submission_inference.get(run_id, context=ActingContext.for_actor(actor))
    return InferenceCandidatesScreen(
        request.client.services, run_id, retained.candidates, awaiting_review=retained.awaiting_review
    )
