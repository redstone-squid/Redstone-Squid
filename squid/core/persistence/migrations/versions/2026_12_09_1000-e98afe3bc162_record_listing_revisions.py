"""Invalidate record listings when their source tables change."""

from alembic import op

revision = "e98afe3bc162"
down_revision = "7ba809ca412f"
branch_labels = None
depends_on = None

_TABLES = ("record_timeline_current", "versions", "record_categories", "record_version_aliases")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE record_listing_revisions (
            source text PRIMARY KEY, revision uuid NOT NULL DEFAULT gen_random_uuid()
        )
    """)
    op.execute("""
        CREATE FUNCTION touch_record_listing_revision() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE record_listing_revisions SET revision = gen_random_uuid() WHERE source = TG_TABLE_NAME;
            RETURN NULL;
        END
        $$
    """)
    for table in _TABLES:
        op.execute(f"INSERT INTO record_listing_revisions (source) VALUES ('{table}')")
        op.execute(f"""
            CREATE TRIGGER touch_record_listing_revision AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION touch_record_listing_revision()
        """)


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TRIGGER touch_record_listing_revision ON {table}")
    op.execute("DROP FUNCTION touch_record_listing_revision()")
    op.execute("DROP TABLE record_listing_revisions")
