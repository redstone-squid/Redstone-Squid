"""Preserve regional query histories under their record terminology."""

from alembic import op

revision = "f681dad64d40"
down_revision = "b67b571ab15c"
branch_labels = None
depends_on = None

_TABLES = (
    ("door_record_competitions", "door_region_queries"),
    ("door_competition_attempts", "door_region_attempts"),
    ("door_competition_snapshots", "door_region_snapshots"),
)

_CONSTRAINTS = (
    ("door_region_queries", "pkey"),
    ("door_region_queries", "identity_key_key"),
    ("door_region_queries", "latest_run_id_fkey"),
    ("door_region_queries", "published_run_id_fkey"),
    ("door_region_attempts", "pkey"),
    ("door_region_attempts", "query_id_fkey"),
    ("door_region_attempts", "run_id_fkey"),
    ("door_region_attempts", "snapshot_digest_fkey"),
    ("door_region_attempts", "outcome_check"),
    ("door_region_attempts", "published_check"),
    ("door_region_snapshots", "pkey"),
)

_COMMENTS = (
    (
        "The latest check and publication for one size-independent door competition.",
        "The latest check and publication for a door record query across opening sizes.",
    ),
    (
        "Immutable regional result or failure for one competition in a computation run.",
        "Immutable regional result or failure for a door record query in a computation run.",
    ),
    (
        "Content-addressed arithmetic inputs shared by competition publications.",
        "Content-addressed arithmetic inputs shared by regional publications.",
    ),
)


def _rename(*, forward: bool) -> None:
    old_tables = {new: old for old, new in _TABLES}

    def names(old: str, new: str) -> tuple[str, str]:
        return (old, new) if forward else (new, old)

    for old, new in _TABLES:
        op.rename_table(*names(old, new))
    for table, suffix in _CONSTRAINTS:
        old_suffix = "competition_id_fkey" if suffix == "query_id_fkey" else suffix
        old, new = names(f"{old_tables[table]}_{old_suffix}", f"{table}_{suffix}")
        target = table if forward else old_tables[table]
        op.execute(f"ALTER TABLE {target} RENAME CONSTRAINT {old} TO {new}")
    attempts = "door_region_attempts" if forward else "door_competition_attempts"
    old, new = names("competition_id", "query_id")
    op.alter_column(attempts, old, new_column_name=new)
    old, new = names("door_record_competitions_id_seq", "door_region_queries_id_seq")
    op.execute(f"ALTER SEQUENCE {old} RENAME TO {new}")
    for old_table, new_table in _TABLES[1:]:
        old, new = names(f"{old_table}_immutable", f"{new_table}_immutable")
        target = new_table if forward else old_table
        op.execute(f"ALTER TRIGGER {old} ON {target} RENAME TO {new}")
    for tables, comments in zip(_TABLES, _COMMENTS, strict=True):
        target = names(*tables)[1]
        comment = names(*comments)[1]
        op.execute(f"COMMENT ON TABLE {target} IS '{comment}'")


def upgrade() -> None:
    _rename(forward=True)


def downgrade() -> None:
    _rename(forward=False)
