"""Index the builds that hold or tie each timeline outcome."""

import sqlalchemy as sa
from alembic import op

revision = "c81f4b6d2e07"
down_revision = "a4d2e9c71f58"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "record_timeline_outcome_builds",
        sa.Column(
            "outcome_id",
            sa.BigInteger(),
            sa.ForeignKey("record_timeline_outcomes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("build_id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "tied", sa.Boolean(), nullable=False, comment="Whether the build ties the holders rather than holding."
        ),
        comment="A build that holds or ties an outcome, so a build's standings can be found.",
    )
    op.create_index("record_timeline_outcome_builds_build_idx", "record_timeline_outcome_builds", ["build_id"])
    op.execute(
        """
        INSERT INTO record_timeline_outcome_builds (outcome_id, build_id, tied)
        SELECT o.id, (holder->>'build_id')::bigint, false
        FROM record_timeline_outcomes o, jsonb_array_elements(o.payload->'holders') holder
        UNION
        SELECT o.id, tie::bigint, true
        FROM record_timeline_outcomes o, jsonb_array_elements_text(o.payload->'ties') tie
        WHERE NOT o.payload->'holders' @> jsonb_build_array(jsonb_build_object('build_id', tie::bigint))
        """
    )


def downgrade() -> None:
    op.drop_table("record_timeline_outcome_builds")
