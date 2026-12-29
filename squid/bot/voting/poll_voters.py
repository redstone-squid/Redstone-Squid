"""Show who voted for what in a poll that names its voters."""

from collections.abc import Mapping
from itertools import batched
from typing import TYPE_CHECKING, Self, override

import squid_ui as ui
from squid.bot.frame import ScreenFrame
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.voting.poll_display import poll_options, vote_count, voter_names
from squid.core.accounts.domain import IdentityProvider
from squid.core.i18n import tr
from squid.core.voting.domain import Voter, VoteSessionSnapshot
from squid_i18n import Text
from squid_ui.ext.discord import Request, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.core.accounts.application import AccountService

router = AppRoutes()

SEE_VOTERS = tr(t"vote-controls-see-voters = See all voters")

NAMES_PER_BLOCK = 100
"""How many names stay together when a long list is split. This many, with the longest question
and choice, still fit in one message."""


async def poll_discord_ids(accounts: AccountService, snapshot: VoteSessionSnapshot) -> dict[Voter, int]:
    """Snowflakes to mention a poll's author by, and its voters if it names them.

    Accounts without a Discord identity are left out.
    """
    resolved: dict[Voter, int] = {}
    account_ids = {snapshot.author_account_id}
    if snapshot.names_voters:
        for selection in snapshot.selections:
            voter = selection.voter
            if voter.discord_user_id is not None:
                resolved[voter] = voter.discord_user_id
            elif voter.account_id is not None:
                account_ids.add(voter.account_id)
    for account_id, account in (await accounts.get_accounts(tuple(account_ids))).items():
        identity = account.most_recent_identity_for(IdentityProvider.DISCORD)
        if identity is not None and identity.discord_id is not None:
            resolved[Voter.account(account_id)] = identity.discord_id
    return resolved


class PollVotersScreen(Screen[None]):
    """Every voter in a poll under the choices they made. The card names only the first few."""

    policy = ResponseSpec(audience="personal", timeout=600)

    def __init__(self, snapshot: VoteSessionSnapshot, discord_ids: Mapping[Voter, int]) -> None:
        self._snapshot = snapshot
        self._discord_ids = discord_ids

    @router.route("/polls/{poll_id}/voters")
    @classmethod
    async def open(cls, request: AppRequest, poll_id: int) -> Self:
        """List the votes as they are now, which may have changed since the button appeared."""
        application = request.client.current_application()
        snapshot = await application.votes.get_session(poll_id)
        if snapshot is None or not snapshot.names_voters or not snapshot.selections:
            raise ScreenUnavailable(tr(t"poll-voters-none = There are no votes to show on this poll right now."))
        return cls(snapshot, await poll_discord_ids(application.accounts, snapshot))

    @override
    def render(self) -> ScreenFrame:
        poll = self._snapshot.poll
        assert poll is not None
        votes = self._snapshot.raw_tallies()
        voters = voter_names(self._snapshot, self._discord_ids)
        blocks: list[ui.LayoutNode[ComponentsV2Target, Request]] = []
        for option_id, label, emoji in poll_options(self._snapshot):
            if not (count := votes.get(option_id, 0)):
                continue
            choice = ui.md(t"{ui.emoji_text(emoji)} **{label}**")
            heading = ui.md(t"{choice} · {vote_count(count)}")
            names = [*voters.get(option_id, ())]
            if (unnamed := count - len(names)) > 0:
                names.append(
                    tr(t"""
                        poll-voters-unnamed = {{ {unnamed} ->
                            [one] 1 person whose name isn't public
                           *[other] {unnamed} people whose names aren't public
                        }}
                        """)
                )
            for block in batched(names, NAMES_PER_BLOCK, strict=False):
                blocks.append(ui.paragraph(ui.md(t"{heading}\n{Text.join(', ', block)}")))
                heading = tr(t"poll-voters-continued = {choice} (continued)")
        return ScreenFrame(
            title=tr(t"poll-voters-title = Who voted"),
            intro=ui.md(t"**{poll.question}**"),
            body=ui.paginated(*blocks, key="voters", page_size=10),
        )
