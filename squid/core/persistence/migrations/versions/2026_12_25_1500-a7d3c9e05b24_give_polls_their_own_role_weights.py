"""Give each server poll its own role weights.

Unfinished polls keep the weights they were using, copied from their server's settings.
"""

import sqlalchemy as sa
from alembic import op

revision = "a7d3c9e05b24"
down_revision = "e4b7d2a16c08"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.create_table(
        "generic_vote_role_weights",
        sa.Column(
            "vote_session_id",
            sa.BigInteger,
            sa.ForeignKey(
                "generic_vote_sessions.vote_session_id",
                name="generic_vote_role_weights_vote_session_id_fkey",
                ondelete="CASCADE",
            ),
            primary_key=True,
        ),
        sa.Column("role_id", sa.BigInteger, primary_key=True),
        sa.Column("multiplier", sa.Float, nullable=False),
        sa.CheckConstraint(
            "multiplier > 0 AND multiplier != 'Infinity'::double precision AND multiplier != 'NaN'::double precision",
            name="generic_vote_role_weights_multiplier_check",
        ),
        comment="A role multiplier one server poll was created with.",
    )
    op.create_table_comment(
        "guild_vote_role_weights",
        "A role multiplier scoped to one guild and session kind. New server polls start from the generic ones.",
    )
    op.execute("""
        INSERT INTO public.generic_vote_role_weights (vote_session_id, role_id, multiplier)
        SELECT p.vote_session_id, w.role_id, w.multiplier
        FROM public.generic_vote_sessions p
        JOIN public.vote_sessions v ON v.id = p.vote_session_id
        JOIN public.guild_vote_role_weights w ON w.guild_id = p.guild_id AND w.kind = 'generic'
        WHERE v.status IN ('open', 'counting', 'review')
    """)


def downgrade() -> None:
    op.create_table_comment("guild_vote_role_weights", "A role multiplier scoped to one guild and session kind.")
    op.drop_table("generic_vote_role_weights")
