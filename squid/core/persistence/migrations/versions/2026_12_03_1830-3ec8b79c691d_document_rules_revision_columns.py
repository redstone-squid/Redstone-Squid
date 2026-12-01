"""Expose the meaning of catalogue rules versions in the database schema."""

from alembic import op

revision = "3ec8b79c691d"
down_revision = "f681dad64d40"
branch_labels = None
depends_on = None

_DESCRIPTIONS = {
    "rules_source_digest": "Pinned digest identifying the rules source adopted for this revision.",
    "ranking_version": "Manually advanced when eligibility or ranking changes.",
    "title_format_version": "Manually advanced when catalogue title generation changes.",
}


def upgrade() -> None:
    for column, description in _DESCRIPTIONS.items():
        op.alter_column("rules_revisions", column, comment=description)


def downgrade() -> None:
    for column in _DESCRIPTIONS:
        op.alter_column("rules_revisions", column, comment=None)
