"""Ballot-safe vote-session routes."""

from typing import Annotated

from litestar import Router, delete, get, post
from litestar.di import Provide
from litestar.params import FromPath, FromQuery, JSONBody
from pydantic import BaseModel, ConfigDict, Field

from squid.api.contract import ANONYMOUS, DEVICE, SERVICE, WEB, WEB_WRITE, browser_only, contract, transport_only
from squid.api.dependencies import BuildQueries, CurrentCaller, Votes, get_build_queries, get_votes
from squid.api.errors import responses
from squid.api.idempotency import reserve_idempotent_before_request
from squid.api.pagination import CursorParam, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.v1.schemas.votes import ReviewVoteSummary, VoteSessionDetail, VoteViewer
from squid.core.errors import AuthorizationError, ConflictError, ValidationError
from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    BuildVoteTarget,
    CastVoteResult,
    ReviewFilters,
    ReviewKind,
    ReviewSort,
    VoteRejection,
    VoteSessionSnapshot,
    VoteStatus,
)
from squid.core.voting.errors import VoteSessionNotFoundError

UserVoter = CurrentCaller


class VoteInput(BaseModel):
    """Everything the caller's ballot should select. Only a multiple-choice poll takes several options."""

    model_config = ConfigDict(extra="forbid")

    option_ids: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(min_length=1, max_length=10)


@get(
    "/",
    responses=responses(400, 401, 403, 422, 503),
    operation_id="vote_session_list",
    security=[WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_review_votes(
    votes: Votes,
    build_queries: BuildQueries,
    caller: CurrentCaller,
    kind: FromQuery[list[ReviewKind] | None] = None,
    status: FromQuery[list[VoteStatus] | None] = None,
    sort: FromQuery[ReviewSort] = ReviewSort.NEWEST,
    not_voted_by_me: FromQuery[bool] = False,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
) -> Page[ReviewVoteSummary]:
    """Page build submission and edit votes for reviewers; `status=open&sort=oldest` is the review queue.

    Repeat `kind` or `status` to include any selected value for that field. `not_voted_by_me` hides
    sessions where the caller's account has a ballot.
    """
    account_id = caller.require_account_id()
    page = await votes.list_reviews(
        ReviewFilters(
            frozenset(kind or ()),
            tuple(status or ()),
            not_voted_by=account_id if not_voted_by_me else None,
        ),
        sort=sort,
        selector=resolve_selector(offset=offset, cursor=cursor),
        page_size=page_size,
    )
    build_ids = [
        session.target.build_id
        for session in page.items
        if isinstance(session.target, BuildVoteTarget | BuildEditVoteTarget)
    ]
    builds = {build.id: build for build in await build_queries.get_summaries(build_ids)}
    submitters = await build_queries.submitters(list(builds))

    def render(session: VoteSessionSnapshot) -> ReviewVoteSummary:
        detail = VoteSessionDetail.from_domain(session, caller_account_id=account_id)
        build = builds.get(detail.build_id) if detail.build_id is not None else None
        return ReviewVoteSummary(
            **dict(detail),
            build=build,
            created_at=session.created_at.to_stdlib(),
            closed_at=session.closed_at.to_stdlib() if session.closed_at else None,
            submitted_by=None if build is None else submitters.get(build.id),
        )

    return Page[ReviewVoteSummary].from_domain(page, render)


@get(
    "/polls",
    responses=responses(400, 422),
    operation_id="network_polls_list",
    security=[ANONYMOUS, SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_network_polls(
    votes: Votes,
    caller: CurrentCaller,
    status: FromQuery[list[VoteStatus] | None] = None,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
) -> Page[VoteSessionDetail]:
    """Page the polls that every server can vote in, newest first.

    Repeat `status` to include any selected value. Read one poll to learn whether the caller may
    vote in it; `viewer` is always null here.
    """
    page = await votes.list_network_polls(
        status or (), selector=resolve_selector(offset=offset, cursor=cursor), page_size=page_size
    )
    return Page[VoteSessionDetail].from_domain(
        page, lambda session: VoteSessionDetail.from_domain(session, caller_account_id=caller.account_id)
    )


@get(
    "/{vote_session_id:int}",
    responses=responses(404, 422, 503),
    operation_id="vote_session_get",
    name="get_vote_session",
    security=[ANONYMOUS, SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def get_vote_session(
    vote_session_id: FromPath[int],
    votes: Votes,
    caller: CurrentCaller,
) -> VoteSessionDetail:
    """Return a build review or network poll without exposing hidden tallies or ballot identities.

    Server polls and log deletion votes are not found here, because the channel they were
    posted in may be private.

    A signed-in caller with a consented account also sees whether they may vote and their weight,
    unless Discord cannot say which roles they have.
    """
    session = await votes.get_session(vote_session_id)
    if session is None or session.home_guild_id is not None:
        raise VoteSessionNotFoundError(vote_session_id)
    detail = VoteSessionDetail.from_domain(session, caller_account_id=caller.account_id)
    if caller.kind != "account" or caller.account_id is None or not session.is_open:
        return detail
    try:
        weight = await votes.base_weight(vote_session_id)
    except DiscordMemberServiceUnavailableError:
        return detail
    match weight:
        case (
            VoteRejection.NOT_ELIGIBLE | VoteRejection.BANNED | VoteRejection.WRONG_GUILD | VoteRejection.OWN_REVIEW
        ) as refusal:
            viewer = VoteViewer(eligible=False, weight=None, refusal=refusal)
        case float():
            viewer = VoteViewer(eligible=True, weight=weight)
        case _:
            viewer = None
    return detail.model_copy(update={"viewer": viewer})


@post(
    "/{vote_session_id:int}/votes",
    responses=responses(400, 401, 403, 404, 409, 429, 503),
    before_request=reserve_idempotent_before_request,
    operation_id="vote_cast",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
)
async def cast_vote(
    vote_session_id: FromPath[int],
    data: JSONBody[VoteInput],
    votes: Votes,
    caller: UserVoter,
) -> VoteSessionDetail:
    """Cast the caller's vote, weighed from their roles in the session's owner guild.

    The options replace any the caller chose before, so repeating the call changes nothing.
    """
    account_id = caller.require_account_id()
    result = await votes.choose(vote_session_id, data.option_ids)
    _raise_vote_rejection(vote_session_id, result)
    assert result.session is not None
    return VoteSessionDetail.from_domain(result.session, caller_account_id=account_id)


@delete(
    "/{vote_session_id:int}/votes",
    responses=responses(400, 401, 403, 404, 409, 429, 503),
    before_request=reserve_idempotent_before_request,
    operation_id="vote_clear",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
)
async def clear_vote(
    vote_session_id: FromPath[int],
    votes: Votes,
    caller: UserVoter,
) -> VoteSessionDetail:
    """Remove the caller's ballot; repeating this keeps it absent."""
    account_id = caller.require_account_id()
    result = await votes.clear_vote(vote_session_id)
    _raise_vote_rejection(vote_session_id, result)
    assert result.session is not None
    return VoteSessionDetail.from_domain(result.session, caller_account_id=account_id)


def _raise_vote_rejection(vote_session_id: int, result: CastVoteResult) -> None:
    match result.rejection:
        case None:
            return
        case VoteRejection.NOT_FOUND:
            raise VoteSessionNotFoundError(vote_session_id)
        case VoteRejection.CLOSED:
            msg = "The vote session is closed."
            raise ConflictError(msg, resource="vote_session")
        case VoteRejection.INVALID_OPTION:
            msg = "Choose from this session's options, and only one unless it is a multiple-choice poll."
            raise ValidationError(msg, resource="vote")
        case VoteRejection.BANNED:
            msg = "You are banned from the Discord server that runs this vote."
            raise AuthorizationError(msg)
        case VoteRejection.OWN_REVIEW:
            msg = "You cannot vote on your own build or edit."
            raise AuthorizationError(msg)
        case VoteRejection.WRONG_GUILD | VoteRejection.NOT_ELIGIBLE | VoteRejection.NOT_AUTHORIZED:
            raise AuthorizationError


router = Router(
    opt={"x-squid-private-response": True},
    dependencies={
        "build_queries": Provide(get_build_queries, sync_to_thread=False),
        "votes": Provide(get_votes, sync_to_thread=False),
    },
    path="/vote-sessions",
    tags=["vote sessions"],
    route_handlers=[list_review_votes, list_network_polls, get_vote_session, cast_vote, clear_vote],
)
