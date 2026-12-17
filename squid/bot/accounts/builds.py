"""Show the names builds credit an account under, and claim older names."""

from collections.abc import Awaitable, Callable
from typing import Any, cast, override
from uuid import UUID

import discord

import squid_ui as ui
from squid.bot.accounts.profile_render import alias_credit_label
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.lookup import pick
from squid.bot.routes import AppRequest
from squid.bot.ui import tr
from squid.core.accounts.domain import ClaimStatus, CreditedAlias
from squid.core.accounts.models import AliasClaim
from squid.core.actors import Actor
from squid.core.pagination import FIRST_PAGE
from squid.core.suggestions.domain import Suggestion
from squid_i18n import Text, md_tr
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, SubmitEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

_RECENT_CLAIMS = 5

_CLAIM_TONES = {
    ClaimStatus.PENDING: ui.Tone.INFO,
    ClaimStatus.APPROVED: ui.Tone.SUCCESS,
    ClaimStatus.REJECTED: ui.Tone.DANGER,
}


class CreditsPanel(ui.Component[ComponentsV2Target, AppRequest]):
    """List the account's credited names and newest claims, and file new claims."""

    _names: tuple[CreditedAlias, ...] = ui.state(())
    _claims: tuple[AliasClaim, ...] = ui.state((), opaque=True)
    _claim_total: int = ui.state(0)

    def __init__(self, client: RedstoneSquid, actor: Callable[[], Awaitable[Actor]], public_id: UUID) -> None:
        self._client = client
        self._actor = actor
        self._public_id = public_id

    async def refresh(self) -> None:
        accounts = self._client.application_for(await self._actor()).accounts
        self._names = await accounts.credited_names()
        claims = await accounts.credit_claim_page(selector=FIRST_PAGE, page_size=_RECENT_CLAIMS)
        self._claims = claims.items
        self._claim_total = claims.total

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        names = self._names
        older = self._claim_total - len(self._claims)
        return (
            ui.section(
                ui.paragraph(
                    Text.join("\n", (alias_credit_label(name.name, name.build_count) for name in names))
                    if names
                    else tr(t"account-credits-none = No published build credits you yet.")
                ),
                title=ui.heading(tr(t"account-credits-heading = Credited names")),
            ),
            ui.section(
                ui.paragraph(
                    tr(
                        t"account-claim-help = If your builds are credited to another name you used, "
                        t"submit a claim. Staff review it before adding the credit to your account."
                    )
                ),
                bool(self._claims) and ui.paragraph(Text.join("\n", map(_claim_line, self._claims))),
                older > 0 and ui.note(_older_claims(older)),
                title=ui.heading(tr(t"account-claim-heading = Claim credit for your builds")),
            ),
            ui.actions(
                ui.action(
                    tr(t"account-search-credit-names = Search credited names"),
                    self._choose_claim,
                    key="search-claims",
                    emphasis=ui.semantic.Emphasis.STRONG,
                ),
                ui.form_trigger(
                    tr(t"account-workspace-claim-creator-credit = Enter a name manually"),
                    _ClaimForm().spec(),
                    key="claim",
                    on_submit=self._claim,
                ),
                ui.routed_action(
                    tr(t"account-credits-builds = Your builds"),
                    BuildBrowseScreen.open_creator_builds.custom_id(public_id=self._public_id),
                    key="builds",
                ),
                key="claim-actions",
                overflow=ui.semantic.ControlOverflow.WRAP,
            ),
        )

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
    filed = ui.md(discord.utils.format_dt(claim.created_at.to_stdlib(), style="R"))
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


def _older_claims(older: int) -> Text:
    return tr(
        t"""
        account-claims-older = {{ $older ->
            [one] {older} older claim
           *[other] {older} older claims
        }}
        """
    )


class _ClaimForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"account-workspace-claim-an-older-creator-name = Claim an older creator name")

    name = ui.forms.TextField(label=tr(t"account-workspace-creator-name = Creator name"), maximum=100)
