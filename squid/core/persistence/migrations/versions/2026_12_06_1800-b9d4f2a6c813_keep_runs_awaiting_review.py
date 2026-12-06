"""Keep inference runs whose candidates still need a category from staff."""

from alembic import op

revision = "b9d4f2a6c813"
down_revision = "a7c2e9d41b58"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "submission_inference_runs",
        "expires_at",
        nullable=True,
        comment="Null while a candidate still needs a category from staff.",
    )
    op.execute(
        "UPDATE submission_inference_runs SET expires_at = NULL "
        "WHERE state = 'completed' AND inputs->>'purpose' = 'submission' AND expires_at > now() "
        "AND EXISTS (SELECT FROM jsonb_array_elements(candidates) c WHERE c->'spec'->>'category' IS NULL)"
    )


def downgrade() -> None:
    op.execute("UPDATE submission_inference_runs SET expires_at = now() + interval '7 days' WHERE expires_at IS NULL")
    op.alter_column("submission_inference_runs", "expires_at", nullable=False, comment=None)
