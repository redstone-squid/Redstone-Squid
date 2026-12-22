"""Store named catalogue filters."""

from alembic import op

revision = "4f1c8a6d3b92"
down_revision = "6b3d9e2f7a41"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE saved_filters (
            id uuid PRIMARY KEY,
            account_id integer NOT NULL REFERENCES accounts ON DELETE CASCADE,
            listing varchar(7) NOT NULL,
            name text NOT NULL,
            query text NOT NULL,
            is_default boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT saved_filters_name_key UNIQUE (account_id, listing, name),
            CONSTRAINT saved_filters_listing_check CHECK (listing IN ('builds', 'records')),
            CONSTRAINT saved_filters_name_length CHECK (length(btrim(name)) BETWEEN 1 AND 80),
            CONSTRAINT saved_filters_query_length CHECK (length(query) <= 4000)
        )
    """)
    op.execute("CREATE UNIQUE INDEX saved_filters_default_key ON saved_filters (account_id, listing) WHERE is_default")
    op.execute(
        "COMMENT ON TABLE saved_filters IS 'A named filter an account keeps for one of the website''s listings.'"
    )
    op.execute(
        "COMMENT ON COLUMN saved_filters.query IS 'The listing page''s URL query. "
        "The website drops fields it no longer knows when opening it.'"
    )
    op.execute(
        "COMMENT ON COLUMN saved_filters.is_default IS 'Whether the website''s link to the listing opens this filter.'"
    )


def downgrade() -> None:
    op.drop_table("saved_filters")
