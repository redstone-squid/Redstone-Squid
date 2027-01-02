"""Review suggestions about creators: credits people ask for, where else to find someone, and merges."""

from collections.abc import Awaitable, Callable, Collection
from dataclasses import KW_ONLY
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, override
from uuid import UUID

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import with_account
from squid.bot.accounts.profile_render import handle_label
from squid.bot.frame import Confirmation
from squid.bot.page_source import PageSource
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants
from squid.core.actors import Actor
from squid.core.creators.application.ports import SuggestionReview
from squid.core.creators.domain.suggestions import SuggestionDecision
from squid.core.creators.errors import CreditOwnedError
from squid.core.errors import AuthorizationError
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.domain.catalogue import ACCOUNT_CLAIM_APPROVE, ACCOUNT_CLAIM_REJECT
from squid_i18n import Text, md_tr, timestamp_text
from squid_ui.ext.discord import ActionEvent, ChoiceEvent, Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

type _Node = ui.LayoutNode[ComponentsV2Target, Request]


class PeopleReview(ui.Component[ComponentsV2Target, Request]):
    """Page through pending suggestions about creators and settle one at a time.

    Approving a credit someone else has asks through `confirmation` before taking it from them.
    """

    client: RedstoneSquid
    _: KW_ONLY
    actor: Callable[[], Awaitable[Actor]]
    grants: Grants
    confirmation: Confirmation

    @override
    def setup(self) -> None:
        self.browser = widgets.Browser[SuggestionReview, ComponentsV2Target, Request](
            PageSource(self._pending),
            key="people",
            identity=lambda review: str(review.suggestion.id),
            label=_label,
            summary=_summary,
            detail=lambda review: _SuggestionDecision(self, review),
            pagination=ui.pages.auto(size=5),
            title=tr(t"people-review-heading = Suggestions about creators"),
            empty=ui.paragraph(tr(t"people-review-empty = Nothing to review.")),
        )

    async def _pending(self, selector: PageSelector, page_size: int) -> Page[SuggestionReview]:
        creators = self.client.application_for(await self.actor()).creators
        return await creators.queue(selector=selector, page_size=page_size)

    @override
    def render(self) -> tuple[_Node, ...]:
        site = self.client.notification_site_url
        if not site:
            return (self.browser,)
        history = ui.link(tr(t"people-review-history = Past decisions"), f"{site}/review?tab=people&status=history")
        return self.browser, ui.action_row(history)

    async def decide(self, suggestion_id: int, decision: SuggestionDecision | None, event: ActionEvent) -> None:
        """Approve what `decision` names, or reject the whole suggestion without one."""
        node = ACCOUNT_CLAIM_REJECT if decision is None else ACCOUNT_CLAIM_APPROVE
        denied = tr(t"people-review-forbidden = You can no longer review these.")
        if not await self.grants.confirm(event, node, denied=denied):
            return

        async def resolve(live: ActionEvent, staff_account_id: int) -> None:
            actor = await self.actor()
            if actor.require_account_id() != staff_account_id:
                raise AuthorizationError
            creators = self.client.application_for(actor).creators
            try:
                review = (
                    await creators.reject(suggestion_id)
                    if decision is None
                    else await creators.approve(suggestion_id, decision)
                )
            except CreditOwnedError as conflict:
                assert decision is not None
                self.confirmation.ask(
                    tr(t"people-reassign-title = Reassign credits"),
                    ui.paragraph(conflict.message),
                    confirm=tr(t"people-reassign = Reassign credits"),
                    note=tr(t"people-reassign-note = The selected credits move to this person."),
                    on_confirm=partial(
                        self.decide,
                        suggestion_id,
                        SuggestionDecision(decision.handles, decision.credit_ids, reassign=True),
                    ),
                )
                return
            self.browser.session.refresh()
            name = review.subject or f"#{suggestion_id}"
            approved, total = review.suggestion.approved_parts, review.suggestion.parts
            message = (
                md_tr(t"people-rejected = Rejected the suggestion about **{name}**.")
                if decision is None
                else md_tr(t"people-approved = Approved {approved} of {total} changes for **{name}**.")
            )
            await live.notice(message, visibility=ui.interactions.Visibility.PUBLIC)

        await with_account(event, resolve)


class _SuggestionDecision(ui.Component[ComponentsV2Target, Request]):
    """One opened suggestion: what it asks for and why, the parts to approve, and the decisions."""

    queue: PeopleReview
    review: SuggestionReview

    credits: tuple[UUID, ...] | None = ui.state(None)
    """The credits chosen to approve, or `None` for all of them."""
    handles: tuple[int, ...] | None = ui.state(None)
    """The positions of the handles chosen to approve, or `None` for all of them."""

    @property
    def _chosen_credits(self) -> Collection[UUID]:
        return tuple(credit.credit_id for credit in self.review.credits) if self.credits is None else self.credits

    @property
    def _chosen_handles(self) -> tuple[int, ...]:
        return tuple(range(len(self.review.handles))) if self.handles is None else self.handles

    def _decision(self, visibility: Literal["public", "staff"] = "public") -> SuggestionDecision:
        return SuggestionDecision(dict.fromkeys(self._chosen_handles, visibility), self._chosen_credits)

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        review, suggestion, grants = self.review, self.review.suggestion, self.queue.grants
        handles, credits = review.handles, review.credits
        nothing = not (
            self._chosen_handles
            or self._chosen_credits
            or suggestion.display_name
            or suggestion.removed_handles
            or suggestion.merge_creator_id
        )
        approving = ACCOUNT_CLAIM_APPROVE in grants
        return (
            ui.paragraph(_summary(review)),
            bool(facts := _facts(review)) and ui.fields(*facts),
            bool(handles)
            and ui.choices(
                *(
                    ui.choice(
                        handle_label(row.handle),
                        key=index,
                        description=_matches(row.matches[0].name) if row.matches else None,
                    )
                    for index, row in enumerate(handles)
                ),
                selection=self._chosen_handles,
                on_change=self._select_handles,
                minimum=0,
                maximum=len(handles),
            ),
            bool(credits)
            and ui.choices(
                *(
                    ui.choice(
                        f"Build #{credit.build_id}",
                        key=credit.credit_id,
                        description=truncate_display_text(
                            credit.given_name
                            or ("" if credit.catalogue_name is None else credit.catalogue_name.reference),
                            100,
                        )
                        or None,
                    )
                    for credit in credits
                ),
                selection=tuple(self._chosen_credits),
                on_change=self._select_credits,
                minimum=0,
                maximum=len(credits),
            ).windowed(),
            ui.actions(
                approving
                and ui.action(
                    tr(t"people-approve = Approve"),
                    partial(self.queue.decide, suggestion.id, self._decision()),
                    tone=ui.Tone.SUCCESS,
                    available=not nothing,
                ),
                approving
                and bool(handles)
                and ui.action(
                    tr(t"people-approve-staff = Approve, show accounts only to staff"),
                    partial(self.queue.decide, suggestion.id, self._decision("staff")),
                    available=not nothing,
                ),
                ACCOUNT_CLAIM_REJECT in grants
                and ui.action(tr(t"people-reject = Reject"), partial(self.queue.decide, suggestion.id, None)),
                overflow="menu",
            ),
        )

    async def _select_credits(self, event: ChoiceEvent[Any, UUID]) -> None:
        self.credits = event.selected

    async def _select_handles(self, event: ChoiceEvent[Any, int]) -> None:
        self.handles = event.selected


def _facts(review: SuggestionReview) -> list[ui.semantic.Field]:
    """What the suggestion says besides the parts chosen one by one."""
    suggestion = review.suggestion
    merge = review.merge
    fields = (
        suggestion.display_name is not None and ui.field(tr(t"people-name = Name"), suggestion.display_name),
        merge is not None
        and ui.field(tr(t"people-merge = Same person as"), merge.name or tr(t"people-unnamed = Unnamed page")),
        bool(review.removed)
        and ui.field(tr(t"people-remove = Remove"), Text.join("\n", map(handle_label, review.removed))),
        bool(review.source) and ui.field(tr(t"people-source = How they know"), review.source),
        bool(review.evidence)
        and ui.field(
            tr(t"people-evidence = Their linked accounts"), Text.join("\n", map(handle_label, review.evidence))
        ),
        review.decide_after is not None
        and ui.field(
            tr(t"people-owner-answer = Waiting for the page's owner until"),
            timestamp_text(review.decide_after.to_stdlib(), style="R"),
        ),
    )
    return [field for field in fields if field]


def _matches(name: str | None) -> Text:
    owner = name or "?"
    return tr(t"people-handle-match = {owner} also has this")


def _label(review: SuggestionReview) -> Text:
    suggestion_id = review.suggestion.id
    name = review.subject or "?"
    return md_tr(t"people-suggestion = #{suggestion_id!s} — {name}")


def _summary(review: SuggestionReview) -> ui.TextLike:
    heading = _label(review)
    author = (review.suggested_by and review.suggested_by.name) or "?"
    age = ui.text.Text(
        t"{ui.timestamp(review.suggestion.created_at.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)}"
    )
    detail = md_tr(t"people-suggested = {author} — suggested {age}")
    return md_tr(
        t"""
        people-suggestion-entry =
            {{ "*" }}*{heading}**
            {detail}
        """,
    )
