"""Document catalogue rules versions and published category membership."""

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
    op.create_table_comment(
        "record_category_memberships",
        "Build IDs at the last publication of a scoped category, including deleted builds awaiting recomputation.",
    )


def downgrade() -> None:
    op.drop_table_comment("record_category_memberships")
    for column in _DESCRIPTIONS:
        op.alter_column("rules_revisions", column, comment=None)
