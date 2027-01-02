"""Semantic creator-credit review workspace tests."""

from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from typing import override
from unittest.mock import AsyncMock
from uuid import UUID

import discord
import pytest
from whenever import Instant

import squid.bot.accounts.claims as claims_view
from squid.bot.accounts.claims import ClaimReviewComponent
from squid.bot.frame import Confirmation
from squid.core.accounts.application import AccountService
from squid.core.accounts.application.ports import ClaimReview, ReviewedCredit
from squid.core.accounts.domain import ClaimStatus
from squid.core.accounts.errors import AliasAlreadyClaimedError
from squid.core.accounts.models import Account, AccountIdentity, AliasClaim
from squid.core.actors import UserActor
from squid.core.builds.history import HistoryActor
from squid.core.pagination import Page, PageSelector, offset_page
from squid.core.permissions.domain.catalogue import ACCOUNT_CLAIM_APPROVE, ACCOUNT_CLAIM_REJECT
from squid_ui.ext.discord import ActionEvent
from squid_ui.ext.discord.testing import stage
from squid_ui.selectors import select
from squid_ui.testing import render_tree, texts
from tests.support.acting import ActorBound
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application

AUTHOR_ID = 11
NOW = Instant.from_utc(2026, 8, 19)


def make_claim(claim_id: int, *, name: str = "Notch", discord_id: int = 555) -> AliasClaim:
    claimant = Account(identities=(AccountIdentity.discord(discord_id),), consent=None, id=42, created_at=NOW)
    return AliasClaim(
        id=claim_id,
        alias_id=9,
        alias_name=name,
        account_id=42,
        status=ClaimStatus.PENDING,
        created_at=NOW,
        claimant=claimant,
    )


class AccountRecorder(ActorBound, AccountService):
    def __init__(self, claims: tuple[AliasClaim, ...], *, conflict: bool = False) -> None:
        self.claims = claims
        self.conflict = conflict
        self.decisions: list[tuple[str, int, int, bool]] = []

    @override
    async def claim_review_page(self, *, selector: PageSelector, page_size: int) -> Page[ClaimReview]:
        reviews = [
            ClaimReview(
                claim,
                HistoryActor("Alex", UUID(int=42)),
                tuple(
                    ReviewedCredit(UUID(key), item["build_id"], catalogue_name("2x2 Door"), None, None)
                    for key, item in (claim.selected_credits or {}).items()
                ),
            )
            for claim in self.claims
        ]
        return offset_page(reviews, offset=selector.offset, page_size=page_size)

    @override
    async def approve_alias_claim(
        self, claim_id: int, *, reassign: bool = False, credit_ids: Collection[UUID] | None = None
    ) -> AliasClaim:
        actor = self.acting_actor()
        staff_account_id = actor.require_account_id()
        self.decisions.append(("approve", claim_id, staff_account_id, reassign))
        if self.conflict and not reassign:
            raise AliasAlreadyClaimedError("Notch", holder_account_id=7, holder_name="Builder")
        return next(claim for claim in self.claims if claim.id == claim_id)

    @override
    async def reject_alias_claim(self, claim_id: int) -> AliasClaim:
        actor = self.acting_actor()
        staff_account_id = actor.require_account_id()
        self.decisions.append(("reject", claim_id, staff_account_id, False))
        rejected = next(claim for claim in self.claims if claim.id == claim_id)
        self.claims = tuple(claim for claim in self.claims if claim is not rejected)
        return rejected


@dataclass(frozen=True)
class ComponentHarness:
    component: ClaimReviewComponent
    accounts: AccountRecorder
    confirmation: Confirmation


@pytest.fixture(autouse=True)
def consented(monkeypatch: pytest.MonkeyPatch) -> None:
    async def with_account(event: ActionEvent, work: Callable[[ActionEvent, int], Awaitable[None]]) -> None:
        await work(event, AUTHOR_ID)

    monkeypatch.setattr(claims_view, "with_account", with_account)


def make_component(claims: tuple[AliasClaim, ...], *, conflict: bool = False) -> ComponentHarness:
    accounts = AccountRecorder(claims, conflict=conflict)
    review_grants = grants(ACCOUNT_CLAIM_APPROVE, ACCOUNT_CLAIM_REJECT)
    confirmation = Confirmation(review_grants)
    component = ClaimReviewComponent(
        FakeClient.serving(bot_application(accounts=accounts)),
        actor=AsyncMock(return_value=UserActor(account_id=AUTHOR_ID)),
        grants=review_grants,
        confirmation=confirmation,
    )
    return ComponentHarness(component, accounts, confirmation)


async def test_the_queue_pages_claims_and_decisions_remove_them() -> None:
    claims = tuple(make_claim(i) for i in range(1, 8))
    harness = make_component(claims)
    async with stage(harness.component) as staged:
        assert staged.has_text("Claim #5 —")
        assert not staged.has_text("Claim #6 —")
        assert "<@555>" in " ".join(staged.texts())
        await staged.select(["Claim #2 — Notch"])
        assert staged.is_enabled("Approve")
        interaction = await staged.press("Reject")
        assert harness.accounts.decisions == [("reject", 2, AUTHOR_ID, False)]
        notice = interaction.response.send_message.await_args.kwargs["view"].to_components()
        assert "Closed <@555>'s claim on **Notch** without crediting it." in str(notice)
        assert not staged.has_text("Claim #2 —")
        assert staged.has_text("Claim #6 —")


async def test_selecting_a_page_of_credits_keeps_other_pages_selected() -> None:
    claim = make_claim(7)
    claim.selected_credits = {str(UUID(int=i)): {"build_id": i, "account_id": None} for i in range(1, 27)}
    harness = make_component((claim,))
    async with stage(harness.component) as staged:
        await staged.select(["Claim #7 — Notch"])
        assert len(staged.query(select(discord.ui.Select)).one().node.options) == 25
        await staged.select(["Build #1"])
        await staged.press(selector='Button[label="Next"]')
        assert staged.query(select(discord.ui.Select)).one().node.options[0].default
        await staged.select([])
        assert staged.is_enabled("Approve")
        await staged.press("Approve")
    assert harness.accounts.decisions == [("approve", 7, AUTHOR_ID, False)]


async def test_a_held_name_asks_before_reassigning_its_credits() -> None:
    harness = make_component((make_claim(7),), conflict=True)
    async with stage(harness.component) as staged:
        await staged.select(["Claim #7 — Notch"])
        await staged.press("Approve")
    question = harness.confirmation.pending
    assert question is not None
    assert "Builder" in " ".join(texts(render_tree(question)))

    async with stage(question) as staged:
        await staged.press("Reassign credits")

    assert harness.accounts.decisions == [("approve", 7, AUTHOR_ID, False), ("approve", 7, AUTHOR_ID, True)]
    assert harness.confirmation.pending is None
