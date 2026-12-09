"""Advance the collection revision when catalogue changes remove or retarget entries."""

from alembic_utils.pg_function import PGFunction
from alembic_utils.pg_trigger import PGTrigger

from alembic import op

revision = "d4f8a11e72b3"
down_revision = "a3c1b02f75d9"
branch_labels = None
depends_on = None

_FUNCTION = """CREATE FUNCTION public.bump_collection_membership_revision() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    UPDATE collections SET revision = revision + 1, updated_at = now()
    WHERE id = OLD.collection_id;
    RETURN NULL;
END;
$$;"""

_TRIGGERS = (
    """CREATE TRIGGER collection_entry_removed
    AFTER DELETE ON public.collection_entries
    FOR EACH ROW EXECUTE FUNCTION public.bump_collection_membership_revision();""",
    """CREATE TRIGGER collection_entry_retargeted
    AFTER UPDATE OF build_id, record_id, creator_id, tag_id ON public.collection_entries
    FOR EACH ROW
    WHEN ((OLD.build_id, OLD.record_id, OLD.creator_id, OLD.tag_id)
        IS DISTINCT FROM (NEW.build_id, NEW.record_id, NEW.creator_id, NEW.tag_id))
    EXECUTE FUNCTION public.bump_collection_membership_revision();""",
)


def upgrade() -> None:
    op.create_entity(PGFunction.from_sql(_FUNCTION))
    for trigger in _TRIGGERS:
        op.create_entity(PGTrigger.from_sql(trigger))


def downgrade() -> None:
    for trigger in _TRIGGERS:
        op.drop_entity(PGTrigger.from_sql(trigger))
    op.drop_entity(PGFunction.from_sql(_FUNCTION))
