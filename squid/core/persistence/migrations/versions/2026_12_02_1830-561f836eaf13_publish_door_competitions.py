"""Keep the published chronology of door competitions across openings."""

import sqlalchemy as sa
from alembic_utils.pg_trigger import PGTrigger

from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "561f836eaf13"
down_revision = "b48d7e02c3af"
branch_labels = None
depends_on = None


_IMMUTABLE = (
    """CREATE TRIGGER door_competition_attempts_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.door_competition_attempts
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();""",
    """CREATE TRIGGER door_competition_snapshots_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.door_competition_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_title_ledger_mutation();""",
)


def upgrade() -> None:
    op.create_table(
        "door_record_competitions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("identity_key", sa.Text(), nullable=False, unique=True),
        sa.Column("identity_document", JSONB(), nullable=False),
        sa.Column("retired", sa.Boolean(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "latest_run_id",
            sa.BigInteger(),
            sa.ForeignKey("record_computation_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "published_run_id", sa.BigInteger(), sa.ForeignKey("record_computation_runs.id", ondelete="RESTRICT")
        ),
        sa.Column("latest_fingerprint", sa.Text()),
        sa.Column("published_fingerprint", sa.Text()),
        comment="The latest check and publication for one size-independent door competition.",
    )
    op.create_table(
        "door_competition_snapshots",
        sa.Column("digest", sa.Text(), primary_key=True),
        sa.Column("document", JSONB(), nullable=False),
        comment="Content-addressed arithmetic inputs shared by competition publications.",
    )
    op.create_table(
        "door_competition_attempts",
        sa.Column(
            "competition_id",
            sa.BigInteger(),
            sa.ForeignKey("door_record_competitions.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "run_id",
            sa.BigInteger(),
            sa.ForeignKey("record_computation_runs.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True)),
        sa.Column("version_id", sa.SmallInteger()),
        sa.Column(
            "snapshot_digest", sa.Text(), sa.ForeignKey("door_competition_snapshots.digest", ondelete="RESTRICT")
        ),
        sa.Column("result", JSONB()),
        sa.Column("published", sa.Boolean(), nullable=False),
        sa.Column("retired", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "(retired AND result IS NULL AND snapshot_digest IS NULL AND published) OR "
            "(NOT retired AND result IS NOT NULL AND snapshot_digest IS NOT NULL)",
            name="door_competition_attempts_outcome_check",
        ),
        sa.CheckConstraint(
            "NOT published OR retired OR (result->>'status' = 'exact') IS TRUE",
            name="door_competition_attempts_published_check",
        ),
        comment="Immutable regional result or failure for one competition in a computation run.",
    )

    for trigger in _IMMUTABLE:
        op.create_entity(PGTrigger.from_sql(trigger))

    op.execute("""
        INSERT INTO public.record_recompute_queue (scope_key, build_kind, target, reasons)
        SELECT 'door', 'door', 'kind', '["door_competitions"]'::jsonb
        WHERE EXISTS (SELECT 1 FROM public.doors WHERE expansion IS NOT NULL)
        ON CONFLICT (scope_key) DO UPDATE SET
            available_at = now(), claimed_at = NULL, claim_token = NULL, attempts = 0, last_error = NULL
    """)


def downgrade() -> None:
    for trigger in _IMMUTABLE:
        op.drop_entity(PGTrigger.from_sql(trigger))
    op.drop_table("door_competition_attempts")
    op.drop_table("door_competition_snapshots")
    op.drop_table("door_record_competitions")
