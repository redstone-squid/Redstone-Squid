"""Give build reviews their own `vote.build.cast` permission.

`vote.poll.cast` used to gate every ballot, build reviews included. Copy each
rule naming it exactly to `vote.build.cast`, so someone denied voting is still
denied on build reviews. Wildcards such as `vote.**` already match both.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "9c4f6b2d8e17"
down_revision: str | Sequence[str] | None = "5a8c2e7f1b34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO permission_grants (pattern, effect, granted_by_account_id, subject_account_id,"
        " subject_role_id, subject_guild_id, scope_guild_id, expires_at, granted_at, reason)"
        " SELECT 'vote.build.cast', effect, granted_by_account_id, subject_account_id,"
        " subject_role_id, subject_guild_id, scope_guild_id, expires_at, granted_at, reason"
        " FROM permission_grants WHERE pattern = 'vote.poll.cast'"
        " ON CONFLICT DO NOTHING"
    )
    op.execute(
        "INSERT INTO permission_role_patterns (role_id, pattern, mode, added_by_account_id, added_at)"
        " SELECT role_id, 'vote.build.cast', mode, added_by_account_id, added_at"
        " FROM permission_role_patterns WHERE pattern = 'vote.poll.cast'"
        " ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM permission_grants WHERE pattern = 'vote.build.cast'")
    op.execute("DELETE FROM permission_role_patterns WHERE pattern = 'vote.build.cast'")
