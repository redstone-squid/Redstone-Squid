"""Record when staff closed a vote with their own result instead of its tally deciding."""

from alembic import op

revision = "f6a433d06bbb"
down_revision = "a19fe936a24b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE vote_sessions ADD COLUMN decided_by_staff boolean NOT NULL DEFAULT false")
    op.execute(
        "COMMENT ON COLUMN vote_sessions.decided_by_staff IS "
        "'Whether staff closed the session with their own result rather than its tally deciding.'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE vote_sessions DROP COLUMN decided_by_staff")
