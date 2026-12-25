"""List retained submission drafts and inferred build candidates."""

from collections.abc import Callable
from functools import partial
from typing import Any, Self, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.frame import ScreenFrame
from squid.bot.page_source import PageListing, PageSource, page_batch
from squid.bot.routes import AppContent, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.ui.drafts.panel import DraftEditorScreen
from squid.bot.submission.ui.drafts.recovery import DraftDeletion, draft_name, help_frame
from squid.bot.submission.ui.inference import reopen_inference
from squid.core.concurrency import task_group
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.submissions.application import StoredDraft
from squid.core.submissions.application.inference_runs import RunListing
from squid.core.submissions.domain import (
    DraftStatus,
)
from squid_i18n import Text, md_tr
from squid_ui.content.text import md
from squid_ui.ext.discord import PressEvent, Screen, ScreenNode

router = AppRoutes()


# Five rows leave room for every draft's three controls and the list navigation.
_PAGE_SIZE = 5


class SavedDraftsScreen(Screen[None, Any, RedstoneSquid]):
    """Browse accessible drafts and build-log candidates, each list in its own tab.

    Asking for help with a draft is a step with its own Back.
    """

    helping: StoredDraft | None = ui.state(None, opaque=True)

    def __init__(
        self,
        account_id: int,
        *,
        inbox: bool,
        drafts: tuple[PageListing[StoredDraft], Page[StoredDraft]],
        runs: tuple[PageListing[RunListing], Page[RunListing]],
    ) -> None:
        """Each list is its listing and its first page. Only lists with items get a tab."""
        self.account_id = account_id
        self.inbox = inbox
        self.navigation = widgets.Navigation()
        draft_listing, first_drafts = drafts
        run_listing, first_runs = runs
        pagination = ui.pages.auto(size=_PAGE_SIZE)
        self.drafts = widgets.BrowseSession[StoredDraft](
            PageSource(draft_listing),
            identity=lambda draft: str(draft.snapshot.id),
            pagination=pagination,
            initial=page_batch(first_drafts),
        )
        self.deletion = DraftDeletion(self.drafts.refresh)
        self.runs = widgets.BrowseSession[RunListing](
            PageSource(run_listing),
            identity=lambda run: str(run.id),
            pagination=pagination,
            initial=page_batch(first_runs),
        )
        tabs = (
            bool(first_drafts.items)
            and widgets.Tab[Any, AppRequest](
                "drafts",
                tr(t"build-drafts-list = Saved drafts"),
                partial(self._list, "drafts", self.drafts, self._draft),
            ),
            bool(first_runs.items)
            and widgets.Tab[Any, AppRequest](
                "runs",
                tr(t"build-drafts-build-log = Build-log posts"),
                partial(self._list, "runs", self.runs, self._candidate),
            ),
        )
        self.tabs = widgets.Tabs(tabs, key="listing") if any(tabs) else None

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

        async def run_page(selector: PageSelector, size: int) -> Page[RunListing]:
            return await inference.list_active(inbox=inbox, selector=selector, page_size=size)

        async with task_group() as tasks:
            first_drafts = tasks.start_soon(draft_page, FIRST_PAGE, _PAGE_SIZE)
            first_runs = tasks.start_soon(run_page, FIRST_PAGE, _PAGE_SIZE)
        screen = cls(
            actor.require_account_id(),
            inbox=inbox,
            drafts=(draft_page, first_drafts.return_value),
            runs=(run_page, first_runs.return_value),
        )
        if screen.tabs is None:
            raise ScreenUnavailable(screen._empty(request.mention))
        return screen

    def _empty(self, mention: Callable[[str], Text]) -> ui.TextLike:
        if self.inbox:
            return tr(t"build-drafts-inbox-empty = No drafts are waiting for staff correction.")
        submit = mention("submit")
        return tr(t"build-drafts-empty = You have no drafts in progress. Start one with {submit}.")

    def _list[ItemT](
        self, key: str, session: widgets.BrowseSession[ItemT], row: Callable[[ItemT], ScreenNode[RedstoneSquid]]
    ) -> AppContent:
        controls = session.controls(key=key)
        items = controls.loaded.batch.items if controls.loaded is not None else ()
        return (
            controls.paginated(*map(row, items), key=f"{key}-items", empty=self._empty(self.mention)),
            *controls.feedback(),
        )

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        ui.provide(widgets.navigation.current, self.navigation)
        if self.helping is not None:
            return help_frame(draft_name(self.helping), self.helping.snapshot.id)
        if self.tabs is None:
            return ScreenFrame(body=ui.paragraph(self._empty(self.mention)))
        return ScreenFrame(
            body=(
                self.deletion.failure is not None and ui.status(self.deletion.failure, tone=ui.Tone.DANGER),
                self.tabs,
            ),
            interrupt=self.deletion.confirmation.pending,
        )

    async def _help(self, draft: StoredDraft, _event: PressEvent[RedstoneSquid]) -> None:
        self.helping = draft
        self.navigation.enter(self, scope=(), is_open=lambda: self.helping is not None, close=self._close_help)

    def _close_help(self) -> None:
        self.helping = None

    async def _ask_delete(self, draft: StoredDraft, _event: PressEvent[RedstoneSquid]) -> None:
        self.deletion.ask(draft)

    def _draft(self, draft: StoredDraft) -> ScreenNode[RedstoneSquid]:
        return ui.cluster(
            ui.paragraph(_draft_line(draft)),
            ui.action_row(
                ui.routed_action(
                    tr(t"build-drafts-open = Open"),
                    DraftEditorScreen.open_draft.custom_id(draft_id=draft.snapshot.id),
                    key=f"open-draft-{draft.snapshot.id}",
                ),
                ui.action(
                    tr(t"draft-recovery-help = Get help"),
                    partial(self._help, draft),
                    key=f"help-{draft.snapshot.id}",
                ),
                draft.viewer(self.account_id).can_discard
                and ui.action(
                    tr(t"draft-recovery-delete = Delete draft"),
                    partial(self._ask_delete, draft),
                    key=f"delete-{draft.snapshot.id}",
                ),
            ),
        ).unbreakable()

    def _candidate(self, run: RunListing) -> ScreenNode[RedstoneSquid]:
        if self.inbox:
            title = md_tr(t"build-drafts-uncategorized = **Build-log post with a build that needs a build kind**")
        elif run.completed:
            title = md_tr(t"build-drafts-detected = **Builds found in your build-log posts**")
        else:
            title = md_tr(t"build-drafts-unread = **Build-log post that couldn't be read yet**")
        return ui.cluster(
            ui.paragraph(title),
            ui.action_row(
                ui.routed_action(
                    tr(t"build-drafts-review = Review"),
                    reopen_inference.custom_id(run_id=run.id),
                    key=f"review-inference-{run.id}",
                ),
                run.source_url is not None
                and ui.link(
                    tr(t"build-source-link = Original Discord message"), run.source_url, key=f"original-{run.id}"
                ),
            ),
        ).unbreakable()


def _draft_line(draft: StoredDraft) -> Text:
    """Describe a draft in the saved drafts list by category, a name, its state, and last edit."""
    answers = draft.snapshot.answers
    credits = answers.get("credits")
    names = (
        [credited for c in credits if isinstance(c, dict) and isinstance(credited := c.get("name"), str)]
        if isinstance(credits, list)
        else []
    )
    name = answers.get("display_name") or ", ".join(names) or None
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
