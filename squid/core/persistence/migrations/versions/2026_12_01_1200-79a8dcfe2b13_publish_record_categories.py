"""Index live categories for the public records listing."""

from alembic import op

revision = "79a8dcfe2b13"
down_revision = "8ab623ce19d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE published_record_categories (
            version_scope text NOT NULL,
            category_key text NOT NULL,
            build_kind text NOT NULL,
            door_size text,
            catalogue_order bigint[] NOT NULL,
            criteria text[] NOT NULL,
            changed_at timestamptz NOT NULL,
            PRIMARY KEY (version_scope, category_key)
        )
    """)
    # Decode legacy keys once for records that were published before the category table.
    op.get_bind().exec_driver_sql(r"""
        WITH live AS (
            SELECT t.version_scope, t.category_key, t.build_kind,
                   array_agg(DISTINCT t.base_title) AS criteria, max(r.computed_at) AS changed_at
            FROM title_results r JOIN record_titles t ON t.id = r.title_id
            GROUP BY t.version_scope, t.category_key, t.build_kind
        ), dimensions AS (
            SELECT live.*,
                   substring(category_key FROM '^door:door\|([0-9]+x[0-9]+(?:x[0-9]+)?)\|') AS opening,
                   substring(category_key FROM '^extender:extender\|[^|]*\|([0-9]+)\|')::bigint AS length,
                   cardinality(string_to_array(substring(category_key FROM ':r\[([0-9,]*)\]:p\['), ',')) AS restrictions
            FROM live
        )
        INSERT INTO published_record_categories
            (version_scope, category_key, build_kind, door_size, catalogue_order, criteria, changed_at)
        SELECT version_scope, category_key, build_kind, opening,
               ARRAY[restrictions, coalesce(split_part(opening, 'x', 1)::bigint, length),
                     split_part(opening, 'x', 2)::bigint, coalesce(nullif(split_part(opening, 'x', 3), '')::bigint, 1)],
               criteria, changed_at
        FROM dimensions
    """)
    op.execute("""
        CREATE INDEX published_categories_catalogue_idx ON published_record_categories
            (version_scope, build_kind, catalogue_order, category_key)
    """)


def downgrade() -> None:
    op.drop_table("published_record_categories")
