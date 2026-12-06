"""Keep ingested drafts until staff submit or discard them, and restore those already expired."""

from alembic import op

revision = "a7c2e9d41b58"
down_revision = "c3e8b1a74d06"
branch_labels = None
depends_on = None

_INGESTED = "inferred AND origin = 'discord' AND inference_run_id IS NOT NULL"


def upgrade() -> None:
    op.alter_column(
        "submission_drafts",
        "expires_at",
        nullable=True,
        comment="When an unsubmitted draft expires; null for ingested drafts, which wait for staff indefinitely.",
    )
    op.execute(
        f"UPDATE submission_drafts SET expires_at = NULL "
        f"WHERE {_INGESTED} AND status IN ('editing', 'processing', 'needs_attention')"
    )
    # Expiry kept the answers and issues; only media jobs were discarded, so staff re-attach files.
    op.execute(
        f"UPDATE submission_drafts SET status = 'needs_attention', expires_at = NULL, updated_at = now() "
        f"WHERE {_INGESTED} AND status = 'expired' AND preparation_issues <> '[]'::jsonb"
    )


def downgrade() -> None:
    op.execute("UPDATE submission_drafts SET expires_at = now() + interval '7 days' WHERE expires_at IS NULL")
    op.alter_column("submission_drafts", "expires_at", nullable=False, comment=None)
