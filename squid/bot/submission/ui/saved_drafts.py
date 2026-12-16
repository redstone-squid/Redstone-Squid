"""List retained submission drafts and inferred build candidates."""

from collections.abc import Callable
from functools import partial
from typing import Any, Self, override
from uuid import UUID

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.frame import ScreenFrame
from squid.bot.page_source import PageListing, PageSource, page_batch
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.ui import drafts as draft_ui
from squid.bot.submission.ui.inference import reopen_inference
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.submissions.application import StoredDraft
from squid.core.submissions.domain import (
    DraftStatus,
)
from squid_i18n import Text, md_tr
from squid_ui.content.text import md
from squid_ui.ext.discord import Screen, ScreenNode

router = AppRoutes()


# Five rows leave room for every draft's three controls and the list navigation.
_PAGE_SIZE = 5


class SavedDraftsScreen(Screen[None, Any, RedstoneSquid]):
    """Browse accessible drafts and build-log candidates, each list in its own tab."""

    def __init__(
        self,
        account_id: int,
        *,
        inbox: bool,
        drafts: tuple[PageListing[StoredDraft], Page[StoredDraft]],
        runs: tuple[PageListing[UUID], Page[UUID]],
    ) -> None:
        """Each list is its listing and its first page. Only lists with items get a tab."""
        self.account_id = account_id
        self.inbox = inbox
        draft_listing, first_drafts = drafts
        run_listing, first_runs = runs
        pagination = ui.pages.auto(size=_PAGE_SIZE)
        self.drafts = widgets.BrowseSession[StoredDraft](
            PageSource(draft_listing),
            identity=lambda draft: str(draft.snapshot.id),
            pagination=pagination,
            initial=page_batch(first_drafts),
        )
        self.runs = widgets.BrowseSession[UUID](
            PageSource(run_listing), identity=str, pagination=pagination, initial=page_batch(first_runs)
        )
        tabs = (
            *(
                (
                    widgets.Tab[Any, AppRequest](
                        "drafts",
                        tr(t"build-drafts-list = Saved drafts"),
                        partial(self._list, "drafts", self.drafts, self._draft),
                    ),
                )
                if first_drafts.items
                else ()
            ),
            *(
                (
                    widgets.Tab[Any, AppRequest](
                        "runs",
                        tr(t"build-drafts-build-log = Build-log posts"),
                        partial(self._list, "runs", self.runs, self._candidate),
                    ),
                )
                if first_runs.items
                else ()
            ),
        )
        self.tabs = widgets.Tabs(tabs, key="listing") if tabs else None

    @router.route("/drafts")
    @classmethod
    async def open_drafts(cls, request: AppRequest, inbox: bool = False) -> Self | None:
        """List the opener's drafts, or the staff correction inbox when `inbox` is set."""
        await ensure_account(request)
        actor = await request.client.actors.resolve(request)
        application = request.client.application_for(actor)
        drafts = application.submission_drafts
        list_drafts = drafts.attention_inbox if inbox else drafts.list_active
        inference = application.submission_inference

        async def draft_page(selector: PageSelector, size: int) -> Page[StoredDraft]:
            return await list_drafts(selector=selector, page_size=size)

        async def run_page(selector: PageSelector, size: int) -> Page[UUID]:
            return await inference.list_active(inbox=inbox, selector=selector, page_size=size)

        screen = cls(
            actor.require_account_id(),
            inbox=inbox,
            drafts=(draft_page, await draft_page(FIRST_PAGE, _PAGE_SIZE)),
            runs=(run_page, await run_page(FIRST_PAGE, _PAGE_SIZE)),
        )
        if screen.tabs is None:
            raise ScreenUnavailable(screen._empty(request.mention))
        return screen

    def _empty(self, mention: Callable[[str], Text]) -> ui.TextLike:
        if self.inbox:
            return tr(t"build-drafts-inbox-empty = No drafts are waiting for staff correction.")
        submit = mention("build submit")
        return tr(t"build-drafts-empty = You have no drafts in progress. Start one with {submit}.")

    def _list[ItemT](
        self, key: str, session: widgets.BrowseSession[ItemT], row: Callable[[ItemT], ScreenNode[RedstoneSquid]]
    ) -> tuple[ScreenNode[RedstoneSquid], ...]:
        controls = session.controls(key=key)
        items = controls.loaded.batch.items if controls.loaded is not None else ()
        steps = controls.page_steps()
        return (
            *(row(item) for item in items),
            *((ui.paragraph(self._empty(self.mention)),) if controls.loaded is not None and not items else ()),
            *((ui.action_row(*steps, key=f"{controls.key}-pages"),) if steps else ()),
            *controls.feedback(),
        )

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        if self.tabs is None:
            return ScreenFrame(body=ui.paragraph(self._empty(self.mention)))
        return ScreenFrame(body=self.tabs)

    def _draft(self, draft: StoredDraft) -> ScreenNode[RedstoneSquid]:
        return ui.cluster(
            ui.paragraph(_draft_line(draft)),
            ui.action_row(
                ui.routed_action(
                    tr(t"build-drafts-open = Open"),
                    draft_ui.DraftEditorScreen.open_draft.custom_id(draft_id=draft.snapshot.id),
                    key=f"open-draft-{draft.snapshot.id}",
                ),
                ui.routed_action(
                    tr(t"draft-recovery-help = Get help"),
                    draft_ui.DraftRecoveryScreen.open.custom_id(draft_id=draft.snapshot.id, mode="help"),
                    key=f"help-{draft.snapshot.id}",
                ),
                *(
                    (
                        ui.routed_action(
                            tr(t"draft-recovery-delete = Delete draft"),
                            draft_ui.DraftRecoveryScreen.open.custom_id(draft_id=draft.snapshot.id, mode="delete"),
                            key=f"delete-{draft.snapshot.id}",
                        ),
                    )
                    if draft.viewer(self.account_id).can_discard
                    else ()
                ),
            ),
        ).unbreakable()

    def _candidate(self, run_id: UUID) -> ScreenNode[RedstoneSquid]:
        return ui.cluster(
            ui.paragraph(
                md_tr(t"build-drafts-uncategorized = **Build-log post with a build that needs a build kind**")
                if self.inbox
                else md_tr(t"build-drafts-detected = **Builds found in your build-log posts**")
            ),
            ui.action_row(
                ui.routed_action(
                    tr(t"build-drafts-review = Review"),
                    reopen_inference.custom_id(run_id=run_id),
                    key=f"review-inference-{run_id}",
                )
            ),
        ).unbreakable()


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
