"""Let a poll accept several choices from each voter.

Revision ID: 6e2f9a7c41d8
Revises: a93d5e2f7c06
Create Date: 2026-12-29 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6e2f9a7c41d8"
down_revision: str | Sequence[str] | None = "a93d5e2f7c06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True

_VOTER_KEYS = {"votes_session_account_key": "account_id", "votes_session_discord_user_key": "discord_user_id"}
_SELECTION_CHECK = "vote_ballot_events_selection_check"

_VOTES = """One option on a voter's ballot and the positive weight it was cast with.

Only polls that allow multiple choices have several rows per voter. The repository
enforces that while it holds the session's lock."""
_PREVIOUS_VOTES = "One voter's selected option and the positive weight it was cast with."

_EVENT_OPTION = (
    "The option cast, or the one taken off a ballot that keeps others. None when the whole ballot was removed."
)
_PREVIOUS_EVENT_OPTION = "The option the ballot selects after a cast, or None after a clear or void."


def _key_votes_by(*columns: str) -> None:
    """Rebuild the unique keys on a session's voters, followed by `columns`."""
    for name, voter in _VOTER_KEYS.items():
        op.drop_index(name, table_name="votes")
        op.create_index(
            name,
            "votes",
            ["vote_session_id", voter, *columns],
            unique=True,
            postgresql_where=sa.text(f"{voter} IS NOT NULL"),
        )


def upgrade() -> None:
    op.add_column(
        "generic_vote_sessions",
        sa.Column(
            "multiple_choice",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="Whether a voter may select more than one option.",
        ),
    )
    _key_votes_by("option_identifier")
    op.create_table_comment("votes", _VOTES, existing_comment=_PREVIOUS_VOTES)
    op.drop_constraint(_SELECTION_CHECK, "vote_ballot_events", type_="check")
    op.create_check_constraint(
        _SELECTION_CHECK,
        "vote_ballot_events",
        "(change = 'cast') = (weight IS NOT NULL) AND (change <> 'cast' OR option_identifier IS NOT NULL)",
    )
    op.alter_column("vote_ballot_events", "option_identifier", comment=_EVENT_OPTION)


def downgrade() -> None:
    # Keep each voter's first choice, since the older schema holds one.
    op.execute(
        "DELETE FROM public.votes v USING public.votes kept WHERE kept.vote_session_id = v.vote_session_id "
        "AND kept.account_id IS NOT DISTINCT FROM v.account_id "
        "AND kept.discord_user_id IS NOT DISTINCT FROM v.discord_user_id AND kept.id < v.id"
    )
    op.execute("DELETE FROM public.vote_ballot_events WHERE change <> 'cast' AND option_identifier IS NOT NULL")
    op.alter_column("vote_ballot_events", "option_identifier", comment=_PREVIOUS_EVENT_OPTION)
    op.drop_constraint(_SELECTION_CHECK, "vote_ballot_events", type_="check")
    op.create_check_constraint(
        _SELECTION_CHECK,
        "vote_ballot_events",
        "(change = 'cast') = (option_identifier IS NOT NULL AND weight IS NOT NULL)",
    )
    op.create_table_comment("votes", _PREVIOUS_VOTES, existing_comment=_VOTES)
    _key_votes_by()
    op.drop_column("generic_vote_sessions", "multiple_choice")
