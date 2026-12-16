"""List retained submission drafts and inferred build candidates."""

from collections.abc import Callable
from functools import partial
from typing import Any, Protocol, Self, override
from uuid import UUID

import squid_ui as ui
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.ui import drafts as draft_ui
from squid.bot.submission.ui.inference import reopen_inference
from squid.bot.ui import CHROME
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, Page, PageAnchor, PageSelector
from squid.core.submissions.application import StoredDraft
from squid.core.submissions.domain import (
    DraftStatus,
)
from squid_i18n import Text, md_tr
from squid_ui.content.text import md
from squid_ui.ext.discord import ActionEvent, NavigateEvent, PressEvent, Screen, ScreenNode

router = AppRoutes()


# Five rows leave room for every draft's three controls and the list navigation.
_PAGE_SIZE = 5


class _PageQuery[T](Protocol):
    async def __call__(self, *, selector: PageSelector, page_size: int) -> Page[T]: ...


class SavedDraftsScreen(Screen[None, Any, RedstoneSquid]):
    """Browse accessible drafts and build-log candidates one service page at a time."""

    drafts: Page[StoredDraft] = ui.state(Page((), 0, None, None), opaque=True)
    runs: Page[UUID] = ui.state(Page((), 0, None, None), opaque=True)
    showing_runs: bool = ui.state(False)
    draft_selector: PageSelector = ui.state(FIRST_PAGE)
    run_selector: PageSelector = ui.state(FIRST_PAGE)

    def __init__(self, account_id: int, *, inbox: bool) -> None:
        self.account_id = account_id
        self.inbox = inbox

    @router.route("/drafts")
    @classmethod
    async def open_drafts(cls, request: AppRequest, inbox: bool = False) -> Self | None:
        """List the opener's drafts, or the staff correction inbox when `inbox` is set."""
        await ensure_account(request)
        actor = await request.client.actors.resolve(request)
        application = request.client.application_for(actor)
        screen = cls(actor.require_account_id(), inbox=inbox)
        drafts = application.submission_drafts
        listing = drafts.attention_inbox if inbox else drafts.list_active
        screen.drafts = await listing(page_size=_PAGE_SIZE)
        screen.runs = await application.submission_inference.list_active(inbox=inbox, page_size=_PAGE_SIZE)
        screen.showing_runs = not screen.drafts.items
        if screen.drafts.items or screen.runs.items:
            return screen
        raise ScreenUnavailable(screen._empty(request.mention))

    def _empty(self, mention: Callable[[str], Text]) -> ui.TextLike:
        if self.inbox:
            return tr(t"build-drafts-inbox-empty = No drafts are waiting for staff correction.")
        submit = mention("build submit")
        return tr(t"build-drafts-empty = You have no drafts in progress. Start one with {submit}.")

    async def _tab(self, event: NavigateEvent[RedstoneSquid]) -> None:
        runs = event.destination == "runs"
        if runs != self.showing_runs:
            await self._load(event, runs, self.run_selector if runs else self.draft_selector)

    async def _page(self, anchor: PageAnchor | None, event: PressEvent[RedstoneSquid]) -> None:
        if anchor is not None:
            await self._load(event, self.showing_runs, anchor.selector())

    async def _load(self, event: ActionEvent[RedstoneSquid], runs: bool, selector: PageSelector) -> None:
        await event.acknowledge()
        request = event.context
        actor = await request.client.actors.resolve(request, refresh=True)
        application = request.client.application_for(actor)
        if actor.require_account_id() != self.account_id:
            # The session belongs to the account that opened it.
            drafts = request.mention("build drafts")
            await event.notice(
                tr(t"build-drafts-account-changed = Your linked account changed. Reopen this list with {drafts}.")
            )
            return
        # If the requested list emptied, check the other list under the same current authority.
        other_selector = self.draft_selector if runs else self.run_selector
        for showing_runs, address in ((runs, selector), (not runs, other_selector)):
            self.showing_runs = showing_runs
            if showing_runs:
                listing = partial(application.submission_inference.list_active, inbox=self.inbox)
                self.runs, self.run_selector = await self._read(listing, address)
                if self.runs.items:
                    return
            else:
                drafts = application.submission_drafts
                self.drafts, self.draft_selector = await self._read(
                    drafts.attention_inbox if self.inbox else drafts.list_active, address
                )
                if self.drafts.items:
                    return

    @staticmethod
    async def _read[T](listing: _PageQuery[T], selector: PageSelector) -> tuple[Page[T], PageSelector]:
        page = await listing(selector=selector, page_size=_PAGE_SIZE)
        if page.total and selector != FIRST_PAGE and not page.items:
            # Drafts can expire or move to a different queue between presses.
            return await listing(selector=FIRST_PAGE, page_size=_PAGE_SIZE), FIRST_PAGE
        return page, selector

    @override
    def render(self) -> tuple[ScreenNode[RedstoneSquid], ...]:
        if not self.runs.items and not self.drafts.items:
            return (ui.paragraph(self._empty(self.mention)),)
        nodes: list[ScreenNode[RedstoneSquid]] = []
        if self.drafts.items and self.runs.items:
            nodes.append(
                ui.navigation(
                    ui.nav_option(tr(t"build-drafts-list = Saved drafts"), key="drafts"),
                    ui.nav_option(tr(t"build-drafts-build-log = Build-log posts"), key="runs"),
                    current="runs" if self.showing_runs else "drafts",
                    on_change=self._tab,
                    key="listing",
                    display=ui.semantic.NavigationDisplay.INDIVIDUAL,
                )
            )
        nodes.extend(self._candidates() if self.showing_runs else self._drafts())
        page = self.runs if self.showing_runs else self.drafts
        if page.prev or page.next:
            nodes.append(
                ui.action_row(
                    ui.action(
                        CHROME.previous, partial(self._page, page.prev), key="previous", available=page.prev is not None
                    ),
                    ui.action(CHROME.next, partial(self._page, page.next), key="next", available=page.next is not None),
                )
            )
        return tuple(nodes)

    def _drafts(self) -> tuple[ScreenNode[RedstoneSquid], ...]:
        return tuple(
            ui.cluster(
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
            for draft in self.drafts.items
        )

    def _candidates(self) -> tuple[ScreenNode[RedstoneSquid], ...]:
        return tuple(
            ui.cluster(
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
            for run_id in self.runs.items
        )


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
