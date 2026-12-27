"""Create the schema and starting rows of a new database.

Replaces every revision up to and including the original f3b8d61c7e29, and keeps that ID so
databases already there have nothing to run.
"""

from pathlib import Path

from alembic import op

revision = "f3b8d61c7e29"
down_revision = None
branch_labels = None
depends_on = None

replaces_sha256 = "d2867aab12c62b28847adb04b1392ed61b722f499e3138750337d05d9f8e836f"
"""Digest of the original script, which older databases recorded."""

_SQL = Path(__file__).resolve().parents[1] / "sql"


def upgrade() -> None:
    # The schema creates functions before the tables they read.
    op.execute("SET LOCAL check_function_bodies = false")
    for name in ("baseline_schema.sql", "baseline_seed.sql"):
        op.get_bind().exec_driver_sql((_SQL / name).read_text(encoding="utf-8").replace("%", "%%"))
    op.execute("SET LOCAL check_function_bodies = true")


def downgrade() -> None:
    msg = "The baseline cannot be downgraded. Restore a backup or recreate the database."
    raise RuntimeError(msg)
