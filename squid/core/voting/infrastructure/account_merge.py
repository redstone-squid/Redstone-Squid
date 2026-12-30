"""Ballot conflict policy inside the account merge transaction."""

from sqlalchemy import Delete, and_, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from squid.core.persistence.account_merge import AccountMergeContext, AccountReference, move_account_references
from squid.core.voting.models import PollTimeZone, Vote

VOTING_REFERENCES = (
    AccountReference("vote_sessions", "author_account_id"),
    AccountReference("vote_ballot_events", "account_id"),
    AccountReference("poll_schedules", "account_id"),
)


def _collapse_votes_statement(context: AccountMergeContext) -> Delete:
    absorbed = aliased(Vote, name="absorbed_vote")
    survivor = aliased(Vote, name="survivor_vote")
    duplicate_sessions = (
        select(absorbed.vote_session_id)
        .join(
            survivor,
            and_(
                survivor.account_id == context.survivor,
                survivor.vote_session_id == absorbed.vote_session_id,
            ),
        )
        .where(absorbed.account_id == context.absorbed)
    )
    return delete(Vote).where(
        Vote.account_id == context.absorbed,
        Vote.vote_session_id.in_(duplicate_sessions),
    )


async def merge_voting(session: AsyncSession, context: AccountMergeContext) -> None:
    """Move authorship, scheduled polls and ballots to the surviving account in the caller's transaction.

    When both accounts voted in one session, retain the survivor's ballot unchanged.
    Both accounts' ballot histories move to the survivor. The survivor's poll time zone wins if both saved one.
    """
    await move_account_references(session, VOTING_REFERENCES, context)
    await session.execute(_collapse_votes_statement(context))
    survivor_zone = select(PollTimeZone.account_id).where(PollTimeZone.account_id == context.survivor)
    await session.execute(
        delete(PollTimeZone).where(PollTimeZone.account_id == context.absorbed, survivor_zone.exists())
    )
    await move_account_references(
        session, (AccountReference("votes", "account_id"), AccountReference("poll_time_zones", "account_id")), context
    )
