"""Store releases in saved filters by number instead of ID, as website addresses name them."""

from alembic import op

revision = "c5e8b1f49d27"
down_revision = "b9d4f2a7e651"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE saved_filters SET filter = filter - 'version_id' || jsonb_build_object('version', (
            SELECT label FROM versions WHERE id = (filter ->> 'version_id')::integer
        )) WHERE listing = 'builds'
    """)
    op.execute("""
        UPDATE saved_filters SET filter = filter || jsonb_build_object('version', coalesce((
            SELECT label FROM versions WHERE id = (filter ->> 'version')::integer
        ), 'all_time')) WHERE listing = 'records' AND filter ->> 'version' ~ '^[0-9]+$'
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE saved_filters SET filter = filter - 'version' || jsonb_build_object('version_id', (
            SELECT id FROM versions WHERE label = filter ->> 'version'
            AND edition = coalesce(filter ->> 'edition', edition) ORDER BY edition DESC LIMIT 1
        )) WHERE listing = 'builds'
    """)
    op.execute("""
        UPDATE saved_filters SET filter = filter || jsonb_build_object('version', coalesce((
            SELECT id::text FROM versions WHERE label = filter ->> 'version' AND edition = filter ->> 'edition'
        ), 'all_time')) WHERE listing = 'records' AND filter ->> 'version' LIKE '%.%'
    """)
