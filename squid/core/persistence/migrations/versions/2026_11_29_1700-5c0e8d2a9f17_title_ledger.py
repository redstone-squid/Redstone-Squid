"""Keep an append-only ledger of published record results.

Each live result seeds the ledger with its holders as of its last publication.
Retired records have no seed, so their ledger starts when they revive.
"""

import sqlalchemy as sa
from alembic_utils.pg_function import PGFunction
from alembic_utils.pg_trigger import PGTrigger
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "5c0e8d2a9f17"
down_revision: str | None = "e72ab1de0439"
branch_labels: str | None = None
depends_on: str | None = None

_REJECT = """CREATE FUNCTION public.reject_title_ledger_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'the title ledger is append-only' USING ERRCODE = '55000';
END;
$$;"""
_IMMUTABLE = """CREATE TRIGGER title_ledger_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.title_ledger
    FOR EACH STATEMENT
    EXECUTE FUNCTION public.reject_title_ledger_mutation();"""

_COMMENT = """What Squid published for a record from `published_at` until the record's next entry.

Unlike RecordHolderHistory, entries are never rewritten: they keep the
holders and measurements as published, even after later edits or rules
changes would compute something else. A publication appends an entry when a
record appears, retires, or revives, or when its holders or their
measurements change. Records published before the ledger existed start with
their result at that time; retired ones start at their next revival."""


def upgrade() -> None:
    op.create_table(
        "title_ledger",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("title_id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "definition_id",
            sa.BigInteger(),
            nullable=False,
            comment="The wording and rules the entry was published under; a retirement keeps the last one.",
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired", sa.Boolean(), nullable=False),
        sa.Column(
            "holders",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="Holders as objects with build_id and metric_snapshot.",
        ),
        sa.CheckConstraint("NOT retired OR holders = '[]'::jsonb", name="title_ledger_retired_holders_check"),
        sa.ForeignKeyConstraint(
            ["definition_id"], ["title_definitions.id"], name="title_ledger_definition_id_fkey", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["record_computation_runs.id"], name="title_ledger_run_id_fkey", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["title_id"], ["record_titles.public_id"], name="title_ledger_title_id_fkey", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="title_ledger_pkey"),
        comment=_COMMENT,
    )
    op.create_index("title_ledger_definition_idx", "title_ledger", ["definition_id"])
    op.create_index("title_ledger_run_idx", "title_ledger", ["run_id"])
    op.create_index("title_ledger_title_published_idx", "title_ledger", ["title_id", "published_at"])
    op.execute("""
        INSERT INTO title_ledger (title_id, run_id, definition_id, published_at, retired, holders)
        SELECT r.title_id, r.run_id, r.definition_id, r.computed_at, false, COALESCE(
            (
                SELECT jsonb_agg(
                    jsonb_build_object('build_id', h.build_id, 'metric_snapshot', h.metric_snapshot)
                    ORDER BY h.rank, h.build_id
                )
                FROM title_holders h WHERE h.result_id = r.id
            ),
            '[]'::jsonb
        )
        FROM title_results r
        ORDER BY r.computed_at, r.title_id
    """)
    op.create_entity(PGFunction.from_sql(_REJECT))
    op.create_entity(PGTrigger.from_sql(_IMMUTABLE))


def downgrade() -> None:
    op.drop_entity(PGTrigger.from_sql(_IMMUTABLE))
    op.drop_entity(PGFunction.from_sql(_REJECT))
    op.drop_table("title_ledger")
