"""Stop recording search queue transitions in work_activity.

Search documents are derived, and nothing outside search descends from their leases, yet their
queues produced most of the table's rows.
"""

from alembic import op

revision = "7d41e0c2a9b6"
down_revision = "5e2b9c4d7a31"
branch_labels = None
depends_on = None

_TRIGGERS = {"search_projection_queue": "id", "search_embedding_queue": "document_id"}


def upgrade() -> None:
    for table in _TRIGGERS:
        op.execute(f"DROP TRIGGER {table}_work_activity ON public.{table}")
    op.execute(
        "DELETE FROM public.work_activity WHERE relation IN ('search_projection_queue', 'search_embedding_queue')"
    )


def downgrade() -> None:
    for table, key in _TRIGGERS.items():
        op.execute(
            f"CREATE TRIGGER {table}_work_activity AFTER INSERT OR UPDATE OR DELETE ON public.{table} "
            f"FOR EACH ROW EXECUTE FUNCTION public.record_work_activity('queue', '{key}')"
        )
