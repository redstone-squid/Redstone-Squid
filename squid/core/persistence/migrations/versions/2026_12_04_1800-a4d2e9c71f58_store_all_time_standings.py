"""Store all-time standings in the timeline tables, with null releases."""

from alembic import op

revision = "a4d2e9c71f58"
down_revision = "78c6a902e51d"
branch_labels = None
depends_on = None

_ARCHIVE = ("record_timeline_publications", "record_timeline_published_outcomes")
_TABLES = ("record_timeline_current", "record_timeline_periods", "record_timeline_published_outcomes")


def upgrade() -> None:
    # 78c6a902e51d created the archive tables without the comments their models declare,
    # and with triggers named apart from the declared entities.
    for table in _ARCHIVE:
        op.execute(f"ALTER TRIGGER reject_mutation ON {table} RENAME TO {table}_immutable")
    op.create_table_comment(
        "record_timeline_publications", "A snapshot of the releases and outcomes shown for a title."
    )
    op.create_table_comment(
        "record_timeline_published_outcomes", "One outcome shared by the releases inside an archived publication."
    )
    for table in _TABLES:
        op.alter_column(table, "releases", nullable=True)
    op.drop_constraint("record_timeline_periods_bounds", "record_timeline_periods", type_="check")
    op.create_check_constraint(
        "record_timeline_periods_bounds",
        "record_timeline_periods",
        "(releases IS NULL OR NOT isempty(releases)) AND NOT isempty(held_during) "
        "AND lower_inc(held_during) AND NOT upper_inc(held_during)",
    )
    op.create_index(
        "record_timeline_current_all_time_key",
        "record_timeline_current",
        ["title_id"],
        unique=True,
        postgresql_where="releases IS NULL",
    )
    op.execute(
        """
        ALTER TABLE record_timeline_periods
        ADD CONSTRAINT record_timeline_periods_all_time_no_overlap
        EXCLUDE USING gist (title_id WITH =, held_during WITH &&) WHERE (releases IS NULL)
        """
    )


def downgrade() -> None:
    for table in _ARCHIVE:
        op.execute(f"ALTER TRIGGER {table}_immutable ON {table} RENAME TO reject_mutation")
    op.drop_table_comment("record_timeline_published_outcomes")
    op.drop_table_comment("record_timeline_publications")
    op.drop_constraint("record_timeline_periods_all_time_no_overlap", "record_timeline_periods")
    op.drop_index("record_timeline_current_all_time_key", "record_timeline_current")
    # The archive rejects deletes; all-time snapshots cannot exist before this revision.
    op.execute("ALTER TABLE record_timeline_published_outcomes DISABLE TRIGGER reject_mutation")
    for table in _TABLES:
        op.execute(f"DELETE FROM {table} WHERE releases IS NULL")
    op.execute("ALTER TABLE record_timeline_published_outcomes ENABLE TRIGGER reject_mutation")
    op.drop_constraint("record_timeline_periods_bounds", "record_timeline_periods", type_="check")
    op.create_check_constraint(
        "record_timeline_periods_bounds",
        "record_timeline_periods",
        "NOT isempty(releases) AND NOT isempty(held_during) AND lower_inc(held_during) AND NOT upper_inc(held_during)",
    )
    for table in _TABLES:
        op.alter_column(table, "releases", nullable=False)
