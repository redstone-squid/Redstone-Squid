"""Public tags, versions, creator profiles, schematic previews, and voting-session reads."""

from dataclasses import dataclass, field
from typing import cast, override
from uuid import UUID

import pytest
from litestar import Litestar, Request
from litestar.di import Provide
from litestar.testing import TestClient

from squid.api.v1.schemas.votes import VoteSessionDetail
from squid.core.accounts.application import AccountService
from squid.core.accounts.domain import (
    CreditedAlias,
    PublicCreatorProfile,
)
from squid.core.accounts.models import CreatorAlias
from squid.core.builds.application import BuildQueryService
from squid.core.catalogue.application import CatalogueStatsService
from squid.core.media.application.build_media import PublishedBuildMedia
from squid.core.records.application import PublicRecordQueryService
from squid.core.schematics.application import SchematicService
from squid.core.tags.application import TagService
from squid.core.versions.application.services import VersionService
from squid.core.voting.application import VoteService
from squid.core.voting.domain import (
    VoteAlias,
    VoteChoice,
    VoteMenu,
    VoteOption,
    Voter,
    VoteSelection,
    VoteSessionSnapshot,
    VoteVisibility,
)
from squid.runtime import ApiApplication
from tests.support.voting import poll_snapshot
from tests.unit.api.fakes import MockDatabaseManager, MockPublicRecords

CREATOR_PUBLIC_ID = UUID("22222222-2222-2222-2222-222222222222")

# Overrides keep service signatures checked while omitting repository construction.
# These fakes implement only the methods reached by the routes tested here.


class AccountFake(AccountService):
    def __init__(self) -> None:
        pass

    @override
    async def get_creator_alias(self, alias: int | str) -> CreatorAlias | None:
        if alias != 7 and (not isinstance(alias, str) or alias.casefold() != "builder"):
            return None
        return CreatorAlias(id=7, name="Builder")

    @override
    async def get_public_profile(self, public_id: UUID) -> PublicCreatorProfile | None:
        if public_id != CREATOR_PUBLIC_ID:
            return None
        return PublicCreatorProfile(
            public_id=CREATOR_PUBLIC_ID,
            hidden=False,
            aliases=(CreditedAlias("Builder", build_count=2), CreditedAlias("OldBuilder")),
            display_name="Builder",
        )


class VoteFake(VoteService):
    def __init__(self, session: VoteSessionSnapshot) -> None:
        self.session = session

    @override
    async def get_session(self, vote_session_id: int) -> VoteSessionSnapshot | None:
        return self.session if vote_session_id == self.session.id else None


@dataclass(frozen=True, slots=True)
class PartialReadServices:
    public_records: PublicRecordQueryService = field(default_factory=MockPublicRecords)
    catalogue_stats: CatalogueStatsService | None = None
    tags: TagService | None = None
    versions: VersionService | None = None
    accounts: AccountService | None = None
    build_queries: BuildQueryService | None = None
    schematics: SchematicService | None = None
    votes: VoteService | None = None
    published_build_media: PublishedBuildMedia | None = None


def _override(
    app: Litestar,
    *,
    tags: TagService | None = None,
    versions: VersionService | None = None,
    accounts: AccountService | None = None,
    build_queries: BuildQueryService | None = None,
    catalogue_stats: CatalogueStatsService | None = None,
    schematics: SchematicService | None = None,
    votes: VoteService | None = None,
    published_build_media: PublishedBuildMedia | None = None,
) -> None:
    """Replace dependencies with only the services required by the tested routes.

    The cast permits a partial graph; it does not verify that a newly reached collaborator
    exists. The service subclasses retain method-signature checking.
    """
    fake_application = cast(
        ApiApplication,
        PartialReadServices(
            tags=tags,
            versions=versions,
            accounts=accounts,
            build_queries=build_queries,
            catalogue_stats=catalogue_stats,
            schematics=schematics,
            votes=votes,
            published_build_media=published_build_media,
        ),
    )

    async def provide_application(request: Request) -> ApiApplication:
        return fake_application

    provider = cast(Provide, app.dependencies["application"])
    provider.dependency = provide_application


def test_creator_alias_never_exposes_linked_account(
    app_factory: tuple[Litestar, MockDatabaseManager],
) -> None:
    app, _database = app_factory
    _override(app, accounts=AccountFake())

    with TestClient(app) as client:
        response = client.get("/v1/creator-aliases/lookup", params={"name": "builder"})
        by_id = client.get("/v1/creator-aliases/7")

    assert response.status_code == 200
    assert by_id.json() == response.json()
    assert response.json() == {"id": 7, "name": "Builder"}
    assert "user_id" not in response.text


def test_hidden_vote_session_omits_ballots_and_live_tallies(
    app_factory: tuple[Litestar, MockDatabaseManager],
) -> None:
    app, _database = app_factory
    session = poll_snapshot(
        id=9,
        author_account_id=123,
        question="Pick a color",
        visibility=VoteVisibility.ANONYMOUS_HIDDEN,
        guild_id=99,
        menu=VoteMenu(
            (
                VoteOption("red", VoteChoice.GENERIC, label="Red"),
                VoteOption("blue", VoteChoice.GENERIC, label="Blue", position=1),
            ),
            (VoteAlias("red", "1"), VoteAlias("blue", "2", position=1)),
        ),
        selections=(VoteSelection(Voter.account(111), 99, "red", "1", 2.5),),
    )
    _override(app, votes=VoteFake(session))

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
    assert client.post("/v1/tags/proposals", json={"name": "Compact"}).status_code == 401
    for action in ("approve", "reject", "archive"):
        assert client.post(f"/v1/tags/proposals/1/{action}", json={"revision": 1}).status_code == 401
    assert client.post("/v1/tags/1/aliases", json={"alias": "Hip", "revision": 1}).status_code == 401
