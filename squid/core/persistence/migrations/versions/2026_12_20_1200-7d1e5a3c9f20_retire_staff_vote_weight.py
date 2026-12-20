"""Retire `vote.weight.staff`: staff ballots weigh the same as everyone else's.

Grants and role patterns naming the node would match nothing once it leaves the
catalogue, so they are deleted. Wildcards such as `vote.**` stay. The downgrade
cannot restore the deleted rules.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "7d1e5a3c9f20"
down_revision: str | Sequence[str] | None = "3e4b7ca9d105"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM permission_grants WHERE pattern = 'vote.weight.staff'")
    op.execute("DELETE FROM permission_role_patterns WHERE pattern = 'vote.weight.staff'")


def downgrade() -> None:
    pass
