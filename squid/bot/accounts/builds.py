"""Show an account's builds in progress and published, and the names they credit it under."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, cast, override
from uuid import UUID

import squid_ui as ui
from squid.bot.accounts.portfolio import PortfolioScreen
from squid.bot.accounts.profile_render import alias_credit_label
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.catalogue.rows import build_row, catalogue_row
from squid.bot.lookup import pick
from squid.bot.routes import AppRequest
from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen
from squid.bot.ui import tr
from squid.core.accounts.domain import ClaimStatus, CreditedAlias
from squid.core.accounts.models import AliasClaim
from squid.core.actors import Actor
from squid.core.auth.application.viewer import SessionCounts
from squid.core.builds.domain.credits import CreditRole
from squid.core.concurrency import task_group
from squid.core.pagination import ChronologicalSort, Page, PageSelector
from squid.core.submissions.application.reviews import (
    PortfolioBuild,
    SubmissionListFilters,
    SubmissionStatus,
    SubmissionSummary,
)
from squid.core.suggestions.domain import Suggestion
from squid.core.vocabulary import CREDIT_ROLES
from squid_i18n import Text, md_tr, timestamp_text
from squid_ui.ext.discord import ActionEvent, ChoiceEvent, PressEvent, Request, SubmitEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

_SHOWN = 5
"""Newest items shown in each list; the catalogue and drafts screens page the rest."""
_NEWEST = PageSelector(sort=ChronologicalSort.NEWEST)
_IN_REVIEW = SubmissionListFilters(statuses=(SubmissionStatus.PENDING, SubmissionStatus.CHANGES_REQUESTED))

_CLAIM_TONES = {
    ClaimStatus.PENDING: ui.Tone.INFO,
    ClaimStatus.APPROVED: ui.Tone.SUCCESS,
    ClaimStatus.REJECTED: ui.Tone.DANGER,
}

type Node = ui.LayoutNode[ComponentsV2Target, AppRequest]


@dataclass(frozen=True, slots=True)
class _Builds:
    counts: SessionCounts
    in_review: Page[SubmissionSummary]
    published: Page[PortfolioBuild]
    names: tuple[CreditedAlias, ...]
    claims: Page[AliasClaim]


class BuildsPanel(ui.Component[ComponentsV2Target, AppRequest]):
    """Show drafts, submissions in review, published builds, credited names and claims."""

    _builds: _Builds | None = ui.state(None, opaque=True)

    def __init__(self, client: RedstoneSquid, actor: Callable[[], Awaitable[Actor]], public_id: UUID) -> None:
        self._client = client
        self._actor = actor
        self._public_id = public_id

    async def refresh(self) -> None:
        app = self._client.application_for(await self._actor())
        viewer = app.viewer_queries
        async with task_group() as tasks:
            session = tasks.start_soon(viewer.session)
            in_review = tasks.start_soon(partial(viewer.submissions, _NEWEST, _SHOWN, filters=_IN_REVIEW))
            published = tasks.start_soon(viewer.portfolio, _NEWEST, _SHOWN)
            names = tasks.start_soon(app.accounts.credited_names)
            claims = tasks.start_soon(partial(app.accounts.credit_claim_page, selector=_NEWEST, page_size=_SHOWN))
        self._builds = _Builds(
            session.return_value[1],
            in_review.return_value,
            published.return_value,
            names.return_value,
            claims.return_value,
        )

    @override
    def render(self) -> tuple[Node, ...]:
        builds = self._builds
        if builds is None:
            return ()
        return (*self._in_progress(builds), *self._published(builds.published), *self._credits(builds))

    def _in_progress(self, builds: _Builds) -> tuple[Node, ...]:
        drafts = builds.counts.drafts
        if not drafts and not builds.in_review.items:
            return ()
        attention = builds.counts.drafts_needing_attention
        section = ui.section(
            bool(drafts) and ui.paragraph(_drafts_line(drafts, attention)),
            bool(builds.in_review.items) and ui.paragraph(Text.join("\n", map(_in_review_row, builds.in_review.items))),
            _more(builds.in_review),
            title=ui.heading(tr(t"account-builds-in-progress = In progress")),
        )
        if not drafts:
            return (section,)
        drafts_screen = SavedDraftsScreen.open_drafts.custom_id()
        open_drafts = ui.routed_action(tr(t"account-builds-open-drafts = Open drafts"), drafts_screen, key="drafts")
        return (section, ui.action_row(open_drafts))

    def _published(self, published: Page[PortfolioBuild]) -> tuple[Node, ...]:
        heading = ui.heading(tr(t"account-builds-published = Published"))
        if not published.items:
            empty = tr(t"account-builds-none-published = None of your builds are published yet.")
            return (ui.section(ui.paragraph(empty), title=heading),)
        return (
            ui.section(
                ui.paragraph(Text.join("\n", map(_published_row, published.items))),
                _more(published),
                title=heading,
            ),
            ui.choices(
                *(
                    ui.choice(build_label(build), key=str(build.build_id), description=build_subtitle(build))
                    for build in published.items
                ),
                key="open-build",
                placeholder=tr(t"account-builds-open = Open a build"),
                on_change=self._open_build,
            ),
            ui.action_row(
                ui.routed_action(
                    tr(t"creator-portfolio = Portfolio"),
                    PortfolioScreen.open.custom_id(public_id=self._public_id),
                    key="portfolio",
                ),
                ui.routed_action(
                    tr(t"account-builds-catalogue = Browse in catalogue"),
                    BuildBrowseScreen.open_creator_builds.custom_id(public_id=self._public_id),
                    key="builds",
                ),
            ),
        )

    def _credits(self, builds: _Builds) -> tuple[Node, ...]:
        names = builds.names
        claims = builds.claims
        return (
            ui.section(
                ui.paragraph(
                    Text.join("\n", (alias_credit_label(name.name, name.build_count) for name in names))
                    if names
                    else tr(t"account-credits-none = No published build credits you yet.")
                ),
                ui.paragraph(
                    tr(
                        t"account-claim-help = If your builds are credited to another name you used, "
                        t"submit a claim. Staff review it before adding the credit to your account."
                    )
                ),
                bool(claims.items) and ui.paragraph(Text.join("\n", map(_claim_line, claims.items))),
                _more(claims),
                title=ui.heading(tr(t"account-credits-heading = Credited names")),
            ),
            ui.actions(
                ui.action(
                    tr(t"account-search-credit-names = Search credited names"),
                    self._choose_claim,
                    key="search-claims",
                ),
                ui.form_trigger(
                    tr(t"account-workspace-claim-creator-credit = Enter a name manually"),
                    _ClaimForm().spec(),
                    key="claim",
                    on_submit=self._claim,
                ),
                key="claim-actions",
                overflow=ui.semantic.ControlOverflow.WRAP,
            ),
        )

    async def _open_build(self, event: ChoiceEvent[RedstoneSquid]) -> None:
        await BuildBrowseScreen.open_detail(event.context, build_id=int(event.selected[0]))

    async def _claim(self, event: SubmitEvent) -> None:
        await self._submit_claim(event, _ClaimForm.from_submission(event).name)

    async def _choose_claim(self, event: PressEvent) -> None:
        await pick(
            cast(PressEvent[RedstoneSquid], event),
            "creators",
            tr(t"account-search-credit-names = Search credited names"),
            self._claim_picked,
            confirm=tr(t"account-submit-claim = Submit claim"),
        )

    async def _claim_picked(self, event: ActionEvent, item: Suggestion) -> None:
        await self._submit_claim(event, item.value)

    async def _submit_claim(self, event: ActionEvent, name: str) -> None:
        claim = await self._client.application_for(await self._actor()).accounts.request_alias_claim(name)
        await self.refresh()
        claim_id = claim.id
        alias_name = claim.alias_name
        await event.notice(
            md_tr(
                t"account-claim-pending-review = Claim #{claim_id!s} for **{alias_name}** is awaiting staff approval.",
            )
        )


def _claim_line(claim: AliasClaim) -> Text:
    """Mark the claim's outcome, then name it and say when it was filed."""
    name = claim.alias_name
    filed = timestamp_text(claim.created_at.to_stdlib(), style="R")
    match claim.status:
        case ClaimStatus.PENDING:
            status = tr(t"account-claim-pending = Awaiting review")
        case ClaimStatus.REJECTED:
            status = tr(t"account-claim-rejected = Not approved")
        case ClaimStatus.APPROVED:
            approved = len(claim.approved_credit_ids)
            count = len(claim.selected_credits)
            status = (
                tr(t"account-claim-approved = Approved")
                if approved >= count
                else tr(t"account-claim-approved-some = Approved {approved} of {count} credits")
            )
    line = md_tr(t"account-claim-line = **{name}** · {status} · filed {filed}")
    return Text(_CLAIM_TONES[claim.status].status_marker) + line


def _more(page: Page[Any]) -> ui.LayoutNode[ComponentsV2Target, AppRequest] | None:
    more = page.total - len(page.items)
    if more <= 0:
        return None
    return ui.note(tr(t"account-builds-more = {more} more"))


def _drafts_line(drafts: int, attention: int) -> Text:
    line = tr(
        t"""
        account-builds-drafts = {{ $drafts ->
            [one] {drafts} draft
           *[other] {drafts} drafts
        }}
        """
    )
    if attention:
        line += Text(" · ") + tr(
            t"""
            account-builds-drafts-attention = {{ $attention ->
                [one] {attention} needs attention
               *[other] {attention} need attention
            }}
            """
        )
    return line


def _in_review_row(submission: SubmissionSummary) -> Text:
    """Name the submission, then say what kind it is and when it was sent."""
    title = submission.title or f"#{submission.build_id}"
    submitted = timestamp_text(submission.submitted_at, style="R")
    kind = (
        tr(t"account-builds-new-build = New build")
        if submission.kind == "new_build"
        else tr(t"account-builds-edit = Edit")
    )
    return catalogue_row(title, md_tr(t"account-builds-submitted = {kind} · submitted {submitted}"))


def _published_row(build: PortfolioBuild) -> Text:
    """Show the build like a catalogue row, with how the account contributed to it."""
    roles = (
        Text.join(", ", (CREDIT_ROLES[CreditRole(role)] for role in build.roles))
        if build.roles
        else tr(t"account-builds-submitter = Submitted")
    )
    return build_row(build.build_id, build_label(build), subtitle=build_subtitle(build), note=roles)


class _ClaimForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"account-workspace-claim-an-older-creator-name = Claim an older creator name")

    name = ui.forms.TextField(label=tr(t"account-workspace-creator-name = Creator name"), maximum=100)
