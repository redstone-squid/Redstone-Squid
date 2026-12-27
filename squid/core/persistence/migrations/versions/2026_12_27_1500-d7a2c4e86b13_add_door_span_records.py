"""Add door records that cover many openings, such as the smallest 3 high door at every width."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "d7a2c4e86b13"
down_revision = "c5e8b1f49d27"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "door_span_records",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("query_id", sa.BigInteger(), nullable=False),
        sa.Column("shape", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=True),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("title_parts", JSONB(), nullable=False),
        sa.Column("result", JSONB(), nullable=False, comment="The last exact comparison, kept while later ones fail."),
        sa.Column(
            "formulas",
            JSONB(),
            nullable=False,
            comment="The opening and volume formulas of each winning variant.",
        ),
        sa.Column(
            "version_id",
            sa.SmallInteger(),
            nullable=True,
            comment="The release the doors were compared at; null for all-time.",
        ),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired", sa.Boolean(), nullable=False),
        sa.CheckConstraint("depth >= 1", name="door_span_records_depth_check"),
        sa.CheckConstraint(
            "(shape IN ('height', 'width') AND size >= 1) OR (shape IN ('square', 'any') AND size IS NULL)",
            name="door_span_records_size_check",
        ),
        sa.ForeignKeyConstraint(["query_id"], ["door_region_queries.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "query_id",
            "shape",
            "size",
            "depth",
            name="door_span_records_identity_key",
            postgresql_nulls_not_distinct=True,
        ),
        comment="A smallest-door record over many openings, such as every 3 high door, within a region query.\n\nThe row and its ID stay when the record retires, so links keep working and it can return.",
    )
    op.create_table(
        "door_span_holders",
        sa.Column("record_id", sa.BigInteger(), nullable=False),
        sa.Column("build_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["record_id"], ["door_span_records.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("record_id", "build_id"),
        comment="A build that wins at least one opening of a current span record.",
    )
    op.create_index("door_span_holders_build_idx", "door_span_holders", ["build_id"])


def downgrade() -> None:
    op.drop_table("door_span_holders")
    op.drop_table("door_span_records")
