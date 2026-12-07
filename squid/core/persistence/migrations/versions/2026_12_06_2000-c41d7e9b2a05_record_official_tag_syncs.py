"""Record which revision of the official tags a deploy applied.

Revision ID: c41d7e9b2a05
Revises: e6b2c8a4d713
Create Date: 2026-12-06 20:00:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c41d7e9b2a05"
down_revision: str | Sequence[str] | None = "e6b2c8a4d713"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.execute("""
        CREATE TABLE official_tag_syncs (
            revision text PRIMARY KEY,
            created_at timestamp with time zone DEFAULT now() NOT NULL
        )
    """)
    op.execute(
        "COMMENT ON TABLE official_tag_syncs IS "
        "'A revision of the official tag definitions that a deploy applied, newest by `created_at`.'"
    )


def downgrade() -> None:
    """Revert this revision when the operation is safe."""
    op.execute("DROP TABLE official_tag_syncs")
