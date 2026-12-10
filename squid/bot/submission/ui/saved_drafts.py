"""List retained submission drafts and inferred build candidates."""

from collections.abc import Sequence
from typing import Self, override

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.ui import drafts as draft_ui
from squid.bot.submission.ui.inference import reopen_inference
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, PageSelector
from squid.core.submissions.application import StoredDraft
from squid.core.submissions.domain import (
    DraftStatus,
)
from squid_i18n import Text, md_tr
from squid_ui.content.text import md
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()


class SavedDraftsScreen(sd.Screen):
    """Keep saved drafts and inference runs reachable across Discord message pages."""

    def __init__(self, nodes: Sequence[sd.ScreenNode]) -> None:
        self.nodes = tuple(nodes)

    @router.route("/drafts")
    @classmethod
    async def open_drafts(cls, request: AppRequest, inbox: bool = False) -> Self | None:
        """List the opener's drafts, or the staff correction inbox when `inbox` is set."""
        await ensure_account(request)
        actor = await request.client.actors.resolve(request)
        application = request.client.application_for(actor)
        if inbox:
            # The screen pages locally, so it needs the whole queue rather than the first API page.
            drafts: list[StoredDraft] = []
            selector: PageSelector | None = FIRST_PAGE
            while selector is not None:
                page = await application.submission_drafts.attention_inbox(selector=selector, page_size=50)
                drafts.extend(page.items)
                selector = page.next.selector() if page.next is not None else None
        else:
            drafts = list(await application.submission_drafts.list_active())
        runs = await application.submission_inference.list_active(inbox=inbox)
        nodes: list[sd.ScreenNode] = [
            sl.cluster(
                sl.paragraph(_draft_line(draft)),
                sl.action_row(
                    sl.routed_action(
                        tr(t"build-drafts-open = Open"),
                        draft_ui.DraftEditorScreen.open_draft.custom_id(draft_id=draft.snapshot.id),
                        key=f"open-draft-{draft.snapshot.id}",
                    ),
                    sl.routed_action(
                        tr(t"draft-recovery-help = Get help"),
                        draft_ui.DraftRecoveryScreen.open.custom_id(draft_id=draft.snapshot.id, mode="help"),
                        key=f"help-{draft.snapshot.id}",
                    ),
                    *(
                        (
                            sl.routed_action(
                                tr(t"draft-recovery-delete = Delete draft"),
                                draft_ui.DraftRecoveryScreen.open.custom_id(draft_id=draft.snapshot.id, mode="delete"),
                                key=f"delete-{draft.snapshot.id}",
                            ),
                        )
                        if draft.viewer(actor.require_account_id()).can_discard
                        else ()
                    ),
                ),
            ).unbreakable()
            for draft in drafts
        ]
        nodes.extend(
            sl.cluster(
                sl.paragraph(
                    md_tr(t"build-drafts-uncategorized = **Build-log post with a build that needs a build kind**")
                    if inbox
                    else md_tr(t"build-drafts-detected = **Builds found in your build-log posts**")
                ),
                sl.action_row(
                    sl.routed_action(
                        tr(t"build-drafts-review = Review"),
                        reopen_inference.custom_id(run_id=run_id),
                        key=f"review-inference-{run_id}",
                    )
                ),
            ).unbreakable()
            for run_id in runs
        )
        if nodes:
            return cls(nodes)
        if inbox:
            raise ScreenUnavailable(tr(t"build-drafts-inbox-empty = No drafts are waiting for staff correction."))
        raise ScreenUnavailable(
            md_tr(t"build-drafts-empty = You have no drafts in progress. Start one with `/build submit`.")
        )

    @override
    def render(self) -> sl.Document[ComponentsV2Target, sd.Request]:
        return sl.Document(self.nodes, key="saved-drafts")


def _draft_line(draft: StoredDraft) -> Text:
    """Describe a draft in the /build drafts list by category, a name, its state, and last edit."""
    answers = draft.snapshot.answers
    creators = answers.get("creators")
    name = answers.get("display_name") or (", ".join(map(str, creators)) if isinstance(creators, list) else None)
    category = draft.snapshot.category.capitalize()
    title = md(t"**{category}** · {name}") if name else md(t"**{category}**")
    match draft.snapshot.status:
        case DraftStatus.PROCESSING:
            state = tr(t"build-drafts-state-creating = Creating the build")
        case DraftStatus.NEEDS_ATTENTION if draft.preparation_retry_at is not None:
            state = tr(t"build-drafts-state-waiting = Waiting for files")
        case DraftStatus.NEEDS_ATTENTION:
            state = tr(t"build-drafts-state-needs-changes = Needs changes")
        case _:
            state = tr(t"build-drafts-state-editing = In progress")
    updated = draft.updated_at.to_stdlib()
    edited = md_tr(t"build-drafts-edited = Edited {updated}")
    return Text(t"{title}\n{state} · {edited}")
