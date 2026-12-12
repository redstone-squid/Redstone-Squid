"""The semantic review workspace for creator credit claims."""

from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from itertools import batched
from math import ceil
from typing import TYPE_CHECKING, Any, override
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import with_account
from squid.bot.accounts.profile_render import present_claimant
from squid.bot.ui import CHROME, tr
from squid.bot.utils.permissions import Grants
from squid.core.accounts.errors import AliasAlreadyClaimedError
from squid.core.accounts.models import AliasClaim
from squid.core.actors import Actor
from squid.core.errors import AuthorizationError
from squid.core.permissions.domain.catalogue import ACCOUNT_CLAIM_APPROVE, ACCOUNT_CLAIM_REJECT
from squid_i18n import md_tr
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

REVIEW_SECONDS = 300
CLAIMS_PER_PAGE = 5


class ClaimReviewComponent(sl.Component[ComponentsV2Target, sd.Request]):
    """Review selected creator-credit claims with authorization checks before decisions.

    An approval that conflicts with an existing owner arms a second approval for
    that claim. Changing selection clears that confirmation state.
    """

    _page: int = sl.state(1)
    selected_id: int | None = sl.state(None)
    included: tuple[str, ...] | None = sl.state(None)
    reassign_armed: int | None = sl.state(None)
    # Pending claims as last fetched from the account service. A decision reloads them inside
    # its action, so they must be state to roll back with it and to trigger the repaint.
    _claims: tuple[AliasClaim, ...] = sl.state(())

    def __init__(
        self,
        client: RedstoneSquid,
        claims: Sequence[AliasClaim],
        *,
        actor: Callable[[], Awaitable[Actor]],
        author_id: int,
        grants: Grants,
        timeout: float = REVIEW_SECONDS,
    ) -> None:
        self._client = client
        self._actor = actor
        self._claims = tuple(claims)
        self._author_id = author_id
        self.grants = grants
        self._timeout = timeout

    @property
    def claims(self) -> tuple[AliasClaim, ...]:
        return self._claims

    @property
    def selected(self) -> AliasClaim | None:
        return next((claim for claim in self._claims if claim.id == self.selected_id), None)

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request], ...]:
        heading = sl.heading(tr(t"claims-review-heading = Creator credit claims awaiting review"))
        if not self._claims:
            return (
                sl.section(
                    heading,
                    sl.paragraph(tr(t"claims-review-empty = No creator credit claims are awaiting review.")),
                    accent=sl.AccentRole.BRAND,
                ),
            )
        total = len(self._claims)
        page = self._page
        pages = ceil(total / CLAIMS_PER_PAGE)
        start = (page - 1) * CLAIMS_PER_PAGE
        shown = self._claims[start : start + CLAIMS_PER_PAGE]
        entries = sl.lines(*(sl.paragraph(_claim_entry(claim), key=str(claim.id)) for claim in shown), separator="\n\n")
        choices = sl.choices(
            *(
                sl.choice(_claim_label(claim), key=str(claim.id), description=present_claimant(claim, mention=False))
                for claim in shown
            ),
            key="claim",
            selection=(str(self.selected_id),) if self.selected_id is not None else (),
            on_change=self._select_claim,
            minimum=1,
            maximum=1,
        )
        navigation = ()
        if pages > 1:
            navigation = (
                sl.note(md_tr(t"claims-view-page-of-in-total = Page {page} of {pages} — {total} in total")),
                sl.action_row(
                    sl.action(
                        CHROME.previous, partial(self._show_page, page - 1), key="claims-previous", available=page > 1
                    ),
                    sl.action(
                        CHROME.next, partial(self._show_page, page + 1), key="claims-next", available=page < pages
                    ),
                ),
            )
        credits = None
        if self.selected is not None and self.selected.selected_credits:
            targets = self.selected.selected_credits
            included = set(targets if self.included is None else self.included)
            credit_pages = [
                sl.choices(
                    *(sl.choice(f"Build #{targets[key]['build_id']}", key=key, description=key) for key in page),
                    key=f"selected-credits-{index}",
                    selection=tuple(key for key in page if key in included),
                    on_change=partial(self._select_credits, page),
                    minimum=0,
                    maximum=len(page),
                )
                for index, page in enumerate(batched(targets, 25, strict=False))
            ]
            credits = sl.paginated(*credit_pages, key="credit-pages", title="", page_size=1)
        buttons: list[sl.semantic.Action[sd.Request]] = []
        if ACCOUNT_CLAIM_APPROVE in self.grants:
            buttons.append(
                sl.action(
                    tr(t"claims-view-take-the-name = Reassign credits")
                    if self.selected_id is not None and self.reassign_armed == self.selected_id
                    else tr(t"claims-view-approve = Approve"),
                    self._approve,
                    key="approve",
                    tone=sl.Tone.DANGER if self.reassign_armed == self.selected_id else sl.Tone.SUCCESS,
                    available=self.selected is not None and self.included != (),
                )
            )
        if ACCOUNT_CLAIM_REJECT in self.grants:
            buttons.append(
                sl.action(
                    tr(t"claims-view-reject = Reject"),
                    self._reject,
                    key="reject",
                    available=self.selected is not None,
                )
            )
        panel = sl.section(
            heading,
            entries,
            choices,
            *navigation,
            credits,
            accent=sl.AccentRole.BRAND,
        )
        return (panel, sl.actions(*buttons, key="claim-actions", overflow="menu"))

    async def _show_page(self, page: int, _event: sd.PressEvent) -> None:
        self._page = page
        self.included = None
        self.selected_id = None
        self.reassign_armed = None

    async def _select_claim(self, event: sd.ChoiceEvent) -> None:
        self.included = None
        self.selected_id = int(event.selected[0])
        self.reassign_armed = None

    async def _select_credits(self, page: tuple[str, ...], event: sd.ChoiceEvent) -> None:
        assert self.selected is not None
        previous = self.selected.selected_credits if self.included is None else self.included
        self.included = tuple(key for key in previous if key not in page) + tuple(event.selected)
        self.reassign_armed = None

    async def _approve(self, event: sd.PressEvent) -> None:
        await self._decide(event, approve=True)

    async def _reject(self, event: sd.PressEvent) -> None:
        await self._decide(event, approve=False)

    async def _decide(self, event: sd.PressEvent, *, approve: bool) -> None:
        claim = self.selected
        if claim is None:
            return
        node = ACCOUNT_CLAIM_APPROVE if approve else ACCOUNT_CLAIM_REJECT
        denied = tr(t"claims-resolve-forbidden = You are no longer allowed to resolve creator claims.")
        if not await self.grants.confirm(event, node, denied=denied):
            return

        async def resolve(live: sd.ActionEvent, staff_account_id: int) -> None:
            await self._resolve(live, claim, staff_account_id, approve=approve)

        await with_account(event, resolve)

    async def _resolve(
        self,
        event: sl.ActionEvent[Any],
        claim: AliasClaim,
        staff_account_id: int,
        *,
        approve: bool,
    ) -> None:
        """Resolve the selected claim or arm explicit reassignment after an ownership conflict."""
        actor = await self._actor()
        if actor.require_account_id() != staff_account_id:
            raise AuthorizationError
        accounts = self._client.application_for(actor).accounts
        try:
            if approve:
                resolved = await accounts.approve_alias_claim(
                    claim.id,
                    reassign=self.reassign_armed == claim.id,
                    credit_ids=[UUID(key) for key in self.included] if self.included is not None else None,
                )
            else:
                resolved = await accounts.reject_alias_claim(claim.id)
        except AliasAlreadyClaimedError as conflict:
            self.reassign_armed = claim.id
            await event.notice(_conflict_text(conflict), visibility=sl.interactions.Visibility.PUBLIC)
            return
        await self._reload()
        name = resolved.alias_name
        claimant = present_claimant(resolved)
        message = (
            md_tr(t"claims-view-credited-to = Approved the selected **{name}** credits for {claimant}.")
            if approve
            else md_tr(
                t"claims-closed-uncredited = Closed {claimant}'s claim on **{name}** without crediting it.",
            )
        )
        await event.notice(message, visibility=sl.interactions.Visibility.PUBLIC)

    async def _reload(self) -> None:
        self._claims = tuple(
            await self._client.application_for(await self._actor()).accounts.pending_alias_claims(with_claimants=True)
        )
        self._page = min(self._page, max(1, ceil(len(self._claims) / CLAIMS_PER_PAGE)))
        self.included = None
        self.selected_id = None
        self.reassign_armed = None


def _claim_entry(claim: AliasClaim) -> sl.TextLike:
    claim_id = claim.id
    name = claim.alias_name
    heading = md_tr(t"claims-view-claim = Claim #{claim_id!s} — {name}")
    claimant = present_claimant(claim)
    age = sl.text.Text(t"{sl.timestamp(claim.created_at.to_stdlib(), style=sl.semantic.TimeStyle.RELATIVE)}")
    detail = md_tr(t"claims-view-opened = {claimant} — opened {age}")
    return md_tr(
        t"""
        bot-claims-view-value =
            {{ "*" }}*{heading}**
            {detail}
        """,
    )


def _claim_label(claim: AliasClaim) -> sl.text.Text:
    claim_id = claim.id
    name = claim.alias_name
    return md_tr(t"claims-view-claim = Claim #{claim_id!s} — {name}")


def _conflict_text(conflict: AliasAlreadyClaimedError) -> sl.TextLike:
    """Explain the second deliberate approval click."""
    warning = tr(t"claims-reapproval-warning = Approving again reassigns the selected credits from them.")
    return sl.text.Text(t"{conflict.message} {warning}")
