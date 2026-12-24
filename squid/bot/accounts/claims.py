"""The semantic review workspace for creator credit claims."""

from collections.abc import Awaitable, Callable, Collection
from functools import partial
from typing import TYPE_CHECKING, override
from uuid import UUID

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import with_account
from squid.bot.accounts.profile_render import present_claimant
from squid.bot.frame import Confirmation
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants
from squid.core.accounts.errors import AliasAlreadyClaimedError
from squid.core.accounts.models import AliasClaim
from squid.core.actors import Actor
from squid.core.errors import AuthorizationError
from squid.core.permissions.domain.catalogue import ACCOUNT_CLAIM_APPROVE, ACCOUNT_CLAIM_REJECT
from squid_i18n import md_tr
from squid_ui.ext.discord import ActionEvent, ChoiceEvent, Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

type _Node = ui.LayoutNode[ComponentsV2Target, Request]


class ClaimReviewComponent(ui.Component[ComponentsV2Target, Request]):
    """Browse pending creator-credit claims and decide one at a time.

    Approving a name someone else holds asks through `confirmation` before reassigning
    their credits to the claimant.
    """

    # Pending claims as last fetched from the account service. A decision reloads them inside
    # its action, so they must be state to roll back with it.
    _claims: tuple[AliasClaim, ...] = ui.state(())

    def __init__(
        self,
        client: RedstoneSquid,
        claims: Collection[AliasClaim],
        *,
        actor: Callable[[], Awaitable[Actor]],
        grants: Grants,
        confirmation: Confirmation,
    ) -> None:
        self._client = client
        self._actor = actor
        self._claims = tuple(claims)
        self.grants = grants
        self.confirmation = confirmation
        self.browser = widgets.Browser[AliasClaim, ComponentsV2Target, Request](
            self._claims,
            key="claims",
            identity=lambda claim: str(claim.id),
            label=_claim_label,
            summary=_claim_entry,
            detail=lambda claim: _ClaimDecision(self, claim),
            pagination=ui.pages.auto(size=5),
            title=tr(t"claims-review-heading = Creator credit claims awaiting review"),
            empty=ui.paragraph(tr(t"claims-review-empty = No creator credit claims are awaiting review.")),
        )

    @property
    def claims(self) -> tuple[AliasClaim, ...]:
        return self._claims

    @override
    def render(self) -> tuple[_Node, ...]:
        site = self._client.notification_site_url
        if not site:
            return (self.browser,)
        history = ui.link(
            tr(t"claims-review-history = Claim history"), f"{site}/review?tab=claims&view=history", key="claim-history"
        )
        return self.browser, ui.action_row(history)

    async def decide(
        self,
        claim: AliasClaim,
        event: ActionEvent,
        *,
        approve: bool,
        credits: Collection[str] | None,
        reassign: bool = False,
    ) -> None:
        """Approve the chosen credits, or all of them when `credits` is `None`, or reject the claim."""
        node = ACCOUNT_CLAIM_APPROVE if approve else ACCOUNT_CLAIM_REJECT
        denied = tr(t"claims-resolve-forbidden = You are no longer allowed to resolve creator claims.")
        if not await self.grants.confirm(event, node, denied=denied):
            return

        async def resolve(live: ActionEvent, staff_account_id: int) -> None:
            actor = await self._actor()
            if actor.require_account_id() != staff_account_id:
                raise AuthorizationError
            accounts = self._client.application_for(actor).accounts
            try:
                if approve:
                    resolved = await accounts.approve_alias_claim(
                        claim.id,
                        reassign=reassign,
                        credit_ids=[UUID(key) for key in credits] if credits is not None else None,
                    )
                else:
                    resolved = await accounts.reject_alias_claim(claim.id)
            except AliasAlreadyClaimedError as conflict:
                self.confirmation.ask(
                    tr(t"claims-reassign-title = Reassign credits"),
                    ui.paragraph(conflict.message),
                    confirm=tr(t"claims-view-take-the-name = Reassign credits"),
                    note=tr(
                        t"claims-reassign-note = Reassigning moves the selected credits from them to the claimant."
                    ),
                    on_confirm=partial(self.decide, claim, approve=True, credits=credits, reassign=True),
                )
                return
            self._claims = tuple(await accounts.pending_alias_claims(with_claimants=True))
            self.browser.session.update(ui.sources.ListSource(self._claims, fixed_groups=True))
            name = resolved.alias_name
            claimant = present_claimant(resolved)
            message = (
                md_tr(t"claims-view-credited-to = Approved the selected **{name}** credits for {claimant}.")
                if approve
                else md_tr(t"claims-closed-uncredited = Closed {claimant}'s claim on **{name}** without crediting it.")
            )
            await live.notice(message, visibility=ui.interactions.Visibility.PUBLIC)

        await with_account(event, resolve)


class _ClaimDecision(ui.Component[ComponentsV2Target, Request]):
    """One opened claim: its details, the credits to approve, and the decisions."""

    included: tuple[str, ...] | None = ui.state(None)
    """The credits chosen to approve, or `None` for all of them."""

    def __init__(self, review: ClaimReviewComponent, claim: AliasClaim) -> None:
        self.review = review
        self.claim = claim

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        claim, grants = self.claim, self.review.grants
        targets = claim.selected_credits or {}
        return (
            ui.paragraph(_claim_entry(claim)),
            bool(targets)
            and ui.choices(
                *(
                    ui.choice(f"Build #{target['build_id']}", key=key, description=key)
                    for key, target in targets.items()
                ),
                key="selected-credits",
                selection=tuple(targets) if self.included is None else self.included,
                on_change=self._select_credits,
                minimum=0,
                maximum=len(targets),
            ).windowed(),
            ui.actions(
                ACCOUNT_CLAIM_APPROVE in grants
                and ui.action(
                    tr(t"claims-view-approve = Approve"),
                    partial(self.review.decide, claim, approve=True, credits=self.included),
                    key="approve",
                    tone=ui.Tone.SUCCESS,
                    available=self.included != (),
                ),
                ACCOUNT_CLAIM_REJECT in grants
                and ui.action(
                    tr(t"claims-view-reject = Reject"),
                    partial(self.review.decide, claim, approve=False, credits=None),
                    key="reject",
                ),
                key="claim-actions",
                overflow="menu",
            ),
        )

    async def _select_credits(self, event: ChoiceEvent) -> None:
        self.included = event.selected


def _claim_entry(claim: AliasClaim) -> ui.TextLike:
    claim_id = claim.id
    name = claim.alias_name
    heading = md_tr(t"claims-view-claim = Claim #{claim_id!s} — {name}")
    claimant = present_claimant(claim)
    age = ui.text.Text(t"{ui.timestamp(claim.created_at.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)}")
    detail = md_tr(t"claims-view-opened = {claimant} — opened {age}")
    return md_tr(
        t"""
        bot-claims-view-value =
            {{ "*" }}*{heading}**
            {detail}
        """,
    )


def _claim_label(claim: AliasClaim) -> ui.text.Text:
    claim_id = claim.id
    name = claim.alias_name
    return md_tr(t"claims-view-claim = Claim #{claim_id!s} — {name}")
