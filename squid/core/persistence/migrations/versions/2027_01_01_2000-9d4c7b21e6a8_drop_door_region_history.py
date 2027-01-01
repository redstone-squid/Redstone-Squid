"""Drop the history of comparing doors at every size, which nothing reads or writes.

The columns that described it on `door_region_queries` stay until no serving release loads them.
"""

from alembic import op

revision = "9d4c7b21e6a8"
down_revision = "c41f7a90d2be"
branch_labels = None
depends_on = None
# The previous release only maps the two tables, and fills the columns itself.
compatible_with_parent = True


def upgrade() -> None:
    # Dropping the foreign keys locks tables that record pages read. Fail rather than hold up
    # those pages behind a long publication; the migration can simply run again.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.execute("DROP TABLE door_region_attempts")
    op.execute("DROP TABLE door_region_snapshots")
    op.execute("""
        ALTER TABLE door_region_queries
            ALTER COLUMN retired DROP NOT NULL,
            ALTER COLUMN checked_at DROP NOT NULL,
            ALTER COLUMN latest_run_id DROP NOT NULL
    """)
    op.execute("COMMENT ON TABLE door_region_queries IS 'A door category that has had a multi-size record.'")


def downgrade() -> None:
    """Restore the structure. The history itself is gone."""
    op.execute("""
        UPDATE door_region_queries
        SET retired = coalesce(retired, false), checked_at = coalesce(checked_at, now()),
            latest_run_id = coalesce(latest_run_id, (SELECT max(id) FROM record_computation_runs))
        WHERE retired IS NULL OR checked_at IS NULL OR latest_run_id IS NULL
    """)
    op.execute("""
        ALTER TABLE door_region_queries
            ALTER COLUMN retired SET NOT NULL,
            ALTER COLUMN checked_at SET NOT NULL,
            ALTER COLUMN latest_run_id SET NOT NULL
    """)
    op.execute("CREATE TABLE door_region_snapshots (digest text PRIMARY KEY, document jsonb NOT NULL)")
    op.execute("""
        CREATE TABLE door_region_attempts (
            query_id bigint NOT NULL REFERENCES door_region_queries ON DELETE RESTRICT,
            run_id bigint NOT NULL REFERENCES record_computation_runs ON DELETE RESTRICT,
            checked_at timestamptz NOT NULL,
            captured_at timestamptz,
            version_id smallint,
            snapshot_digest text REFERENCES door_region_snapshots ON DELETE RESTRICT,
            result jsonb,
            published boolean NOT NULL,
            retired boolean NOT NULL,
            PRIMARY KEY (query_id, run_id),
            CONSTRAINT door_region_attempts_outcome_check CHECK (
                (retired AND result IS NULL AND snapshot_digest IS NULL AND published)
                OR (NOT retired AND result IS NOT NULL AND snapshot_digest IS NOT NULL)
            ),
            CONSTRAINT door_region_attempts_published_check CHECK (
                NOT published OR retired OR (result->>'status' = 'exact') IS TRUE
            )
        )
    """)
    for table, comment in (
        ("door_region_snapshots", "Content-addressed arithmetic inputs shared by regional publications."),
        (
            "door_region_queries",
            "The latest check and publication for a door record query across opening sizes.",
        ),
        (
            "door_region_attempts",
            "Immutable regional result or failure for a door record query in a computation run.",
        ),
    ):
        op.execute(f"COMMENT ON TABLE {table} IS '{comment}'")
    for table in ("door_region_snapshots", "door_region_attempts"):
        op.execute(f"""
            CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION reject_title_ledger_mutation()
        """)
