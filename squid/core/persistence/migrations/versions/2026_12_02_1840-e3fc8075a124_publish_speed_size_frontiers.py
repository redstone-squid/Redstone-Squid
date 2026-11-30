"""Store speed-size frontier publications and reconstructed point histories."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "e3fc8075a124"
down_revision = "561f836eaf13"
branch_labels = None
depends_on = None

_TITLES = "'first', 'fastest', 'smallest', 'fastest_smallest', 'smallest_fastest'"


def upgrade() -> None:
    op.drop_constraint("record_titles_base_title_check", "record_titles")
    op.create_check_constraint(
        "record_titles_base_title_check", "record_titles", f"base_title IN ({_TITLES}, 'frontier')"
    )
    op.add_column("record_titles", sa.Column("frontier_history", JSONB()))
    op.add_column("title_results", sa.Column("frontier", JSONB()))
    op.add_column("title_ledger", sa.Column("frontier", JSONB()))
    op.add_column(
        "record_input_generations",
        sa.Column("frontier_baselined", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute("""
        INSERT INTO public.record_recompute_queue (scope_key, build_kind, target, reasons)
        SELECT build_kind, build_kind, 'kind', '["frontier_baseline"]'::jsonb
        FROM public.record_input_generations AS generations
        WHERE EXISTS (SELECT 1 FROM public.record_titles WHERE build_kind = generations.build_kind)
           OR EXISTS (
               SELECT 1 FROM public.builds WHERE category = initcap(generations.build_kind) AND submission_status = 1
           )
        ON CONFLICT (scope_key) DO UPDATE SET
            available_at = now(), claimed_at = NULL, claim_token = NULL, attempts = 0, last_error = NULL
    """)


def downgrade() -> None:
    # Restoring this constraint first preserves published ledger entries if a frontier already exists.
    op.drop_constraint("record_titles_base_title_check", "record_titles")
    op.create_check_constraint("record_titles_base_title_check", "record_titles", f"base_title IN ({_TITLES})")
    op.drop_column("record_input_generations", "frontier_baselined")
    op.drop_column("title_ledger", "frontier")
    op.drop_column("title_results", "frontier")
    op.drop_column("record_titles", "frontier_history")
