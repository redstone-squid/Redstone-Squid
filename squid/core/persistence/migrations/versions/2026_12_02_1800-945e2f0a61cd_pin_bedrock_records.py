"""Maintain a separate current release for Bedrock records."""

import sqlalchemy as sa
from alembic import op

revision = "945e2f0a61cd"
down_revision = "1c4a8ef236b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "record_settings",
        sa.Column("bedrock_version_id", sa.SmallInteger(), sa.ForeignKey("versions.id", ondelete="RESTRICT")),
    )

    op.execute("""
        INSERT INTO public.record_recompute_queue (scope_key, build_kind, target, reasons)
        SELECT DISTINCT build_kind, build_kind, 'kind', '["edition_split"]'::jsonb
        FROM public.record_titles
        ON CONFLICT (scope_key) DO UPDATE SET
            available_at = now(), claimed_at = NULL, claim_token = NULL, attempts = 0, last_error = NULL
    """)


def downgrade() -> None:
    op.drop_column("record_settings", "bedrock_version_id")
