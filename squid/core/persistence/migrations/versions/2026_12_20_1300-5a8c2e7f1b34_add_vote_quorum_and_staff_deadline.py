"""Give threshold votes a quorum and build reviews a staff deadline.

A threshold vote now closes only once `quorum` people have voted. Existing
sessions get quorum 1, so they keep closing as they did. Build reviews still
open go to staff seven days after they opened, matching the new default.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from squid.core.persistence.types import InstantUTC

revision: str = "5a8c2e7f1b34"
down_revision: str | Sequence[str] | None = "7d1e5a3c9f20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "vote_sessions_threshold_kind_check"

_WITH_QUORUM = (
    "CASE WHEN kind = 'generic'"
    " THEN pass_threshold IS NULL AND fail_threshold IS NULL AND quorum IS NULL"
    " ELSE pass_threshold IS NOT NULL AND fail_threshold IS NOT NULL AND quorum IS NOT NULL"
    " AND pass_threshold > 0 AND fail_threshold < 0 AND quorum > 0"
    " END"
)

_WITHOUT_QUORUM = (
    "CASE WHEN kind = 'generic'"
    " THEN pass_threshold IS NULL AND fail_threshold IS NULL"
    " ELSE pass_threshold IS NOT NULL AND fail_threshold IS NOT NULL"
    " AND pass_threshold > 0 AND fail_threshold < 0"
    " END"
)

_SETTINGS_CONSTRAINT = "runtime_settings_vote_closure"


def upgrade() -> None:
    op.add_column(
        "vote_sessions",
        sa.Column(
            "quorum",
            sa.SmallInteger(),
            nullable=True,
            comment="Ballots required before either threshold decides, or None for a generic poll.",
        ),
    )
    op.add_column(
        "vote_sessions",
        sa.Column(
            "staff_review_at",
            InstantUTC(),
            nullable=True,
            comment="When a build review still open goes to staff to decide; None for other kinds.",
        ),
    )
    op.execute("UPDATE vote_sessions SET quorum = 1 WHERE kind <> 'generic'")
    op.execute(
        "UPDATE vote_sessions SET staff_review_at = created_at + interval '7 days'"
        " WHERE kind IN ('build', 'build_edit')"
    )
    # The updates queue deferred trigger events, and Postgres refuses to ALTER a
    # table with pending ones, so fire them now.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.drop_constraint(_CONSTRAINT, "vote_sessions", type_="check")
    op.create_check_constraint(_CONSTRAINT, "vote_sessions", _WITH_QUORUM)

    for name, default in (("build_vote_quorum", 5), ("delete_vote_quorum", 3), ("build_vote_staff_days", 7)):
        op.add_column(
            "runtime_settings",
            sa.Column(name, sa.SmallInteger(), nullable=False, server_default=sa.text(str(default))),
        )
    op.create_check_constraint(
        _SETTINGS_CONSTRAINT,
        "runtime_settings",
        "build_vote_quorum > 0 AND delete_vote_quorum > 0 AND build_vote_staff_days BETWEEN 1 AND 365",
    )


def downgrade() -> None:
    op.drop_constraint(_SETTINGS_CONSTRAINT, "runtime_settings", type_="check")
    for name in ("build_vote_staff_days", "delete_vote_quorum", "build_vote_quorum"):
        op.drop_column("runtime_settings", name)
    op.drop_constraint(_CONSTRAINT, "vote_sessions", type_="check")
    op.create_check_constraint(_CONSTRAINT, "vote_sessions", _WITHOUT_QUORUM)
    op.drop_column("vote_sessions", "staff_review_at")
    op.drop_column("vote_sessions", "quorum")
