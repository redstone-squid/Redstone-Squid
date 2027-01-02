"""What public reads must not reveal: linked accounts, hidden ballots, anonymous voters, moderation queues."""

from typing import override
from uuid import UUID

import pytest
from litestar.testing import TestClient

from squid.api.v1.schemas.votes import VoteSessionDetail
from squid.core.creators.application.services import CreatorService
from squid.core.creators.domain.names import CreditedNameCount
from squid.core.creators.domain.profiles import PublicCreatorProfile
from squid.core.creators.models import CreditedNameEntry
from squid.core.voting.application import VoteService
from squid.core.voting.domain import (
    PollScope,
    VoteAlias,
    VoteChoice,
    VoteMenu,
    VoteOption,
    Voter,
    VoteSelection,
    VoteSessionSnapshot,
    VoteVisibility,
)
from tests.support.voting import poll_snapshot
from tests.unit.api.fakes import build_app

CREATOR_PUBLIC_ID = UUID("22222222-2222-2222-2222-222222222222")

# Overrides keep service signatures checked while omitting repository construction.
# These fakes implement only the methods reached by the routes tested here.


class CreatorFake(CreatorService):
    def __init__(self) -> None:
        pass

    @override
    async def get_credited_name(self, name: int | str) -> CreditedNameEntry | None:
        if name != 7 and (not isinstance(name, str) or name.casefold() != "builder"):
            return None
        return CreditedNameEntry(id=7, name="Builder")

    @override
    async def get_public_profile(self, public_id: UUID) -> PublicCreatorProfile | None:
        if public_id != CREATOR_PUBLIC_ID:
            return None
        return PublicCreatorProfile(
            public_id=CREATOR_PUBLIC_ID,
            hidden=False,
            aliases=(CreditedNameCount("Builder", build_count=2), CreditedNameCount("OldBuilder")),
            display_name="Builder",
        )


class VoteFake(VoteService):
    def __init__(self, session: VoteSessionSnapshot) -> None:
        self.session = session

    @override
    async def get_session(self, vote_session_id: int) -> VoteSessionSnapshot | None:
        return self.session if vote_session_id == self.session.id else None


def test_creator_alias_never_exposes_linked_account() -> None:
    app, _database = build_app(creators=CreatorFake())

    with TestClient(app) as client:
        response = client.get("/v1/credited-names/lookup", params={"name": "builder"})
        by_id = client.get("/v1/credited-names/7")

    assert response.status_code == 200
    assert by_id.json() == response.json()
    assert response.json() == {"id": 7, "name": "Builder"}
    assert "user_id" not in response.text


def test_server_polls_are_not_public() -> None:
    session = poll_snapshot(id=9, visibility=VoteVisibility.VISIBLE_LIVE)
    app, _database = build_app(services={"votes": VoteFake(session)})

    with TestClient(app) as client:
        assert client.get("/v1/vote-sessions/9").status_code == 404


def test_hidden_vote_session_omits_ballots_and_live_tallies() -> None:
    session = poll_snapshot(
        id=9,
        author_account_id=123,
        question="Pick a color",
        visibility=VoteVisibility.ANONYMOUS_HIDDEN,
        guild_id=None,
        scope=PollScope.NETWORK,
        menu=VoteMenu(
            (
                VoteOption("red", VoteChoice.GENERIC, label="Red"),
                VoteOption("blue", VoteChoice.GENERIC, label="Blue", position=1),
            ),
            (VoteAlias("red", "1"), VoteAlias("blue", "2", position=1)),
        ),
        selections=(VoteSelection(Voter.account(111), 99, "red", "1", 2.5),),
    )
    app, _database = build_app(services={"votes": VoteFake(session)})

    with TestClient(app) as client:
        response = client.get("/v1/vote-sessions/9")

    assert response.status_code == 200
    payload = response.json()
    assert payload["tallies"] is None
    assert payload["options"] == [
        {"id": "red", "label": "Red", "choice": "generic", "multiplier": 1.0, "position": 0},
        {"id": "blue", "label": "Blue", "choice": "generic", "multiplier": 1.0, "position": 1},
    ]
    assert "111" not in response.text
    assert "author_id" not in response.text


@pytest.mark.parametrize("visibility", [VoteVisibility.ANONYMOUS_LIVE, VoteVisibility.ANONYMOUS_HIDDEN])
def test_anonymous_polls_do_not_name_their_voters(visibility: VoteVisibility) -> None:
    selections = (VoteSelection(Voter.account(111), 99, "red", "1", 2.5, "Alex"),)

    assert VoteSessionDetail.from_domain(poll_snapshot(visibility=visibility, selections=selections)).voters is None


def test_tag_moderation_requires_authentication(client: TestClient) -> None:
    assert client.get("/v1/tags/proposals").status_code == 401
    assert client.post("/v1/tags/proposals", json={"name": "Piston count", "value_type": "numeric"}).status_code == 401
    for action in ("approve", "reject", "archive"):
        assert client.post(f"/v1/tags/proposals/1/{action}", json={"revision": 1}).status_code == 401
    assert client.post("/v1/tags/1/aliases", json={"alias": "Hip", "revision": 1}).status_code == 401
