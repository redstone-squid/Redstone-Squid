"""Name the three inputs identifying a catalogue rules revision."""

from alembic import op

revision = "b67b571ab15c"
down_revision = "e3fc8075a124"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("document_hash", "rules_source_digest"),
    ("calculator_version", "ranking_version"),
    ("formatter_version", "title_format_version"),
)


def upgrade() -> None:
    for old, new in _COLUMNS:
        op.alter_column("rules_revisions", old, new_column_name=new)
    op.execute(
        "COMMENT ON TABLE rules_revisions IS 'The rules source, ranking implementation and title format used for a catalogue publication.'"
    )


def downgrade() -> None:
    for old, new in _COLUMNS:
        op.alter_column("rules_revisions", new, new_column_name=old)
    op.execute(
        "COMMENT ON TABLE rules_revisions IS 'Calculator and formatter versions with a mutable activation timestamp.'"
    )
