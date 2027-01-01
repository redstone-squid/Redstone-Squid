"""Activate record rules for each build kind separately."""

import sqlalchemy as sa
from alembic import op

revision = "e83b5d07a1c4"
down_revision = "4f6c1b8a3e50"
branch_labels = None
depends_on = None
# The previous release still activates rules through `rules_revisions.activated_at`, which stays until
# nothing can roll back to it.
compatible_with_parent = True


def upgrade() -> None:
    op.add_column(
        "record_input_generations",
        sa.Column(
            "rules_revision_id",
            sa.BigInteger(),
            nullable=True,
            comment="The rules that the kind's records are published under.",
        ),
    )
    op.create_foreign_key(
        "record_input_generations_rules_revision_id_fkey",
        "record_input_generations",
        "rules_revisions",
        ["rules_revision_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    # Kinds whose rules stay the same must not recompute, so they start from the shared revision.
    op.execute(
        "UPDATE public.record_input_generations SET rules_revision_id = "
        "(SELECT id FROM public.rules_revisions WHERE activated_at IS NOT NULL ORDER BY activated_at DESC LIMIT 1)"
    )


def downgrade() -> None:
    op.drop_column("record_input_generations", "rules_revision_id")
