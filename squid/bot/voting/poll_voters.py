"""Show who voted for what in a poll that names its voters."""

from collections import defaultdict
from collections.abc import Mapping
from itertools import batched
from typing import TYPE_CHECKING, Self, override

import squid_ui as ui
from squid.bot.frame import ScreenFrame
from squid.bot.voting.poll_display import poll_options, vote_count
from squid.core.accounts.domain import IdentityProvider
from squid.core.i18n import tr
from squid.core.voting.domain import Voter, VoteSessionSnapshot
from squid_i18n import Text
from squid_ui.ext.discord import Request, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.core.accounts.application import AccountService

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

    @classmethod
    async def load(cls, accounts: AccountService, snapshot: VoteSessionSnapshot) -> Self:
        return cls(snapshot, await poll_discord_ids(accounts, snapshot))

    @override
    def render(self) -> ScreenFrame:
        poll = self._snapshot.poll
        assert poll is not None
        voters: defaultdict[str, list[Voter]] = defaultdict(list)
        for selection in self._snapshot.selections:
            voters[selection.option_id].append(selection.voter)
        blocks: list[ui.LayoutNode[ComponentsV2Target, Request]] = []
        for option_id, label, emoji in poll_options(self._snapshot):
            if not (chosen := voters[option_id]):
                continue
            choice = ui.md(t"{ui.emoji_text(emoji)} **{label}**")
            heading = ui.md(t"{choice} · {vote_count(len(chosen))}")
            names = [ui.mention(self._discord_ids[voter]) for voter in chosen if voter in self._discord_ids]
            if (unnamed := len(chosen) - len(names)) > 0:
                names.append(
                    tr(t"""
                        poll-voters-unlinked = {{ {unnamed} ->
                            [one] 1 person without a linked Discord account
                           *[other] {unnamed} people without a linked Discord account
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
