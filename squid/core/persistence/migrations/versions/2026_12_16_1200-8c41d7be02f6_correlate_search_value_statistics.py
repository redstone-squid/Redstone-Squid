"""Estimate how many search values a field and its value match together."""

from alembic import op

revision = "8c41d7be02f6"
down_revision = "5ef37fb6461e"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    # The planner otherwise multiplies the two frequencies. It expects a few thousand
    # fastest records instead of tens of thousands, and looks each one up separately.
    op.execute("""
        CREATE STATISTICS public.search_values_text_stats (mcv)
        ON field_name, normalized_text FROM public.search_values
    """)
    op.execute("""
        CREATE STATISTICS public.search_values_numeric_stats (mcv)
        ON field_name, numeric_value FROM public.search_values
    """)
    op.execute("ANALYZE public.search_values")


def downgrade() -> None:
    op.execute("DROP STATISTICS public.search_values_text_stats, public.search_values_numeric_stats")
