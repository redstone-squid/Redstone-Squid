"""Store source message IDs in drafts and pending reviews as text, which browsers do not round."""

from alembic import op

revision = "d3b7f05c9a1e"
down_revision = "8c41d7be02f6"
branch_labels = None
depends_on = None

# Approving a review compares its stored document with a newly encoded one, so both must use
# the same format. Other stored documents are decoded first, which accepts either.
_COLUMNS = (
    ("submission_drafts", "answers"),
    ("submission_drafts", "edit_source"),
    ("build_vote_sessions", "changes"),
    ("build_vote_sessions", "proposal_patch"),
    ("submission_revision_proposals", "spec"),
    ("submission_revision_proposals", "before"),
    ("submission_revision_proposals", "after"),
)


def _rewrite(pattern: str, replacement: str) -> None:
    # Quotes inside a JSON string are escaped, so the pattern matches only real keys.
    for table, column in _COLUMNS:
        op.execute(f"""
            UPDATE public.{table}
            SET {column} = regexp_replace({column}::text, '{pattern}', '{replacement}', 'g')::jsonb
            WHERE {column}::text ~ '{pattern}'
        """)


def upgrade() -> None:
    _rewrite('"source_message_id": ([0-9]+)', r'"source_message_id": "\1"')


def downgrade() -> None:
    _rewrite('"source_message_id": "([0-9]+)"', r'"source_message_id": \1')
