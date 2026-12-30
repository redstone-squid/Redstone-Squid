"""Ballot-safe vote-session representations."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from whenever import Instant

from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.history import HistoryActor
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    BuildVoteTarget,
    PollScope,
    VoteKind,
    VoteOption,
    Voter,
    VoteRejection,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)


class VoteOptionSummary(BaseModel):
    """A stable vote option without Discord-specific reaction aliases."""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str | None
    choice: str
    multiplier: float
    """Scales the voter's weight, so one session can offer a small and a big approve."""
    position: int

    @classmethod
    def from_domain(cls, option: VoteOption) -> VoteOptionSummary:
        return cls(
            id=option.id,
            label=option.label,
            choice=option.choice.value,
            multiplier=option.multiplier,
            position=option.position,
        )


class VoteTallies(BaseModel):
    """Vote totals by option, with raw counts and weighted scores."""

    model_config = ConfigDict(extra="forbid")

    raw: dict[str, int]
    weighted: dict[str, float]
    upvotes: float
    downvotes: float
    net: float
    ballots: int
    """How many people have voted, which the quorum counts."""


class VotePollSummary(BaseModel):
    """Public generic-poll metadata."""

    model_config = ConfigDict(extra="forbid")

    question: str
    description: str
    """Markdown shown under the question. Empty when the author wrote none."""
    visibility: VoteVisibility
    scope: PollScope
    """Whether the poll accepts ballots from one server or from every server."""
    multiple_choice: bool
    """Whether a ballot may select more than one option."""
    winner_count: int
    """How many options win, more if the last place is tied."""
    winning_option_ids: list[str] | None
    """The options that won, highest score first. Null until the poll closes."""
    edited_at: datetime | None
    """When the question or description last changed after voting began."""
    deadline: datetime
    voting_ended_at: datetime | None


class OwnVoteSelection(BaseModel):
    """The options on the authenticated caller's own ballot."""

    model_config = ConfigDict(extra="forbid")

    option_ids: list[str]


class VoteViewer(BaseModel):
    """Whether the caller may vote in the session, and the weight a ballot would get now."""

    model_config = ConfigDict(extra="forbid")

    eligible: bool
    weight: float | None
    """Weight before the chosen option's multiplier; null when not eligible."""
    refusal: VoteRejection | None = None
    """Why the caller may not vote; null when eligible."""


class VoteVoter(BaseModel):
    """One option on a ballot in a poll that shows who voted. A voter who chose several has one entry for each."""

    model_config = ConfigDict(extra="forbid")

    name: str | None
    """Null if the voter's profile is hidden or they have no account."""
    option_id: str


class VoteSessionDetail(BaseModel):
    """Vote status, permitted totals, and the caller's own selection if present.

    Tallies are null while the session's visibility rules hide them. `voters` is null
    unless the session shows who voted, which only `visible_live` polls do.
    """

    model_config = ConfigDict(extra="forbid")

    id: int
    kind: VoteKind
    status: VoteStatus
    result: VoteSessionResult
    pass_threshold: int | None
    fail_threshold: int | None
    quorum: int | None
    """Ballots needed before either threshold decides; null for a generic poll."""
    staff_review_at: datetime | None
    """When an undecided build review goes to staff; null for other kinds."""
    awaits_staff: bool
    """Whether this open review is past `staff_review_at`, so staff should decide it."""
    submission_id: UUID | None = None
    build_id: int | None
    options: list[VoteOptionSummary]
    tallies: VoteTallies | None
    denial_reasons: dict[str, int]
    """How many voters gave each reason for denying a build review, by reason code, most common first."""
    poll: VotePollSummary | None
    own_selection: OwnVoteSelection | None
    voters: list[VoteVoter] | None
    viewer: VoteViewer | None = None
    """Null for anonymous callers, sessions that no longer accept ballots, and while Discord cannot be asked."""

    @classmethod
    def from_domain(cls, session: VoteSessionSnapshot, *, caller_account_id: int | None = None) -> VoteSessionDetail:
        tallies = None
        if session.shows_tallies:
            tallies = VoteTallies(
                raw=dict(session.raw_tallies()),
                weighted=dict(session.weighted_tallies()),
                upvotes=session.upvotes,
                downvotes=session.downvotes,
                net=session.net_votes,
                ballots=session.turnout,
            )
        poll = session.poll
        thresholds = session.thresholds
        own = () if caller_account_id is None else session.selections_for(Voter.account(caller_account_id))
        return cls(
            id=session.id,
            kind=session.kind,
            status=session.status,
            result=session.result,
            pass_threshold=None if thresholds is None else thresholds.pass_threshold,
            fail_threshold=None if thresholds is None else thresholds.fail_threshold,
            quorum=None if thresholds is None else thresholds.quorum,
            staff_review_at=None if session.staff_review_at is None else session.staff_review_at.to_stdlib(),
            awaits_staff=session.awaits_staff(Instant.now()),
            submission_id=session.target.submission_id
            if isinstance(session.target, BuildVoteTarget | BuildEditVoteTarget)
            else None,
            build_id=session.target.build_id
            if isinstance(session.target, BuildVoteTarget | BuildEditVoteTarget)
            else None,
            options=[VoteOptionSummary.from_domain(option) for option in session.menu.options],
            tallies=tallies,
            denial_reasons=dict(session.denial_reasons()),
            poll=(
                None
                if poll is None
                else VotePollSummary(
                    question=poll.question,
                    description=poll.description,
                    visibility=poll.visibility,
                    scope=poll.scope,
                    multiple_choice=poll.multiple_choice,
                    winner_count=poll.winner_count,
                    winning_option_ids=[option.id for option in session.leading_options()]
                    if session.status is VoteStatus.CLOSED
                    else None,
                    edited_at=poll.edited_at.to_stdlib() if poll.edited_at else None,
                    deadline=poll.deadline.to_stdlib(),
                    voting_ended_at=None if poll.voting_ended_at is None else poll.voting_ended_at.to_stdlib(),
                )
            ),
            own_selection=OwnVoteSelection(option_ids=[selection.option_id for selection in own]) if own else None,
            voters=None
            if session.is_anonymous
            else [VoteVoter(name=selection.name, option_id=selection.option_id) for selection in session.selections],
        )


class ReviewVoteSummary(VoteSessionDetail):
    """A build review vote with the build it decides on.

    `build` is null if the build has been deleted since the vote opened.
    """

    build: PublicBuildSummary | None
    created_at: datetime
    closed_at: datetime | None = None
    submitted_by: HistoryActor | None
