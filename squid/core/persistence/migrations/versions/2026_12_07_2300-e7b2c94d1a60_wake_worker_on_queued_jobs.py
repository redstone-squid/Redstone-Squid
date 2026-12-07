"""Wake the worker when a job queue receives work.

The schematic, render, media and finalization queues were found only by polling
every 0.25 seconds. An insert into any of them now notifies `squid_worker_jobs`,
so the worker can poll rarely and still start new work at once.
"""

from alembic_utils.pg_function import PGFunction
from alembic_utils.pg_trigger import PGTrigger

from alembic import op

revision = "e7b2c94d1a60"
down_revision = "a490ea4fe624"
branch_labels = None
depends_on = None

_FUNCTION = "CREATE FUNCTION public.notify_worker_jobs() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nBEGIN\n    -- Same contract as squid_domain_events: NOTIFY arrives only after commit and\n    -- is a latency hint. Workers still poll their queues as the durable signal.\n    -- Only inserts notify: claims are updates, so notifying on them would wake\n    -- the worker into another claim, forever.\n    PERFORM pg_notify('squid_worker_jobs', TG_TABLE_NAME);\n    RETURN NULL;\nEND;\n$$;"

_TRIGGERS = (
    "CREATE TRIGGER media_normalization_jobs_notify_worker\n    AFTER INSERT ON public.media_normalization_jobs\n    FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();",
    "CREATE TRIGGER schematic_jobs_notify_worker\n    AFTER INSERT ON public.schematic_jobs\n    FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();",
    "CREATE TRIGGER schematic_render_queue_notify_worker\n    AFTER INSERT ON public.schematic_render_queue\n    FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();",
    "CREATE TRIGGER submission_finalization_jobs_notify_worker\n    AFTER INSERT ON public.submission_finalization_jobs\n    FOR EACH STATEMENT EXECUTE FUNCTION public.notify_worker_jobs();",
)


def upgrade() -> None:
    op.create_entity(PGFunction.from_sql(_FUNCTION))
    for trigger in _TRIGGERS:
        op.create_entity(PGTrigger.from_sql(trigger))


def downgrade() -> None:
    for trigger in _TRIGGERS:
        op.drop_entity(PGTrigger.from_sql(trigger))
    op.drop_entity(PGFunction.from_sql(_FUNCTION))
