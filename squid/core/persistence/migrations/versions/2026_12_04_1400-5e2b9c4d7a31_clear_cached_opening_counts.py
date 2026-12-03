"""Clear cached record filter counts, which now suggest door openings instead of listing sizes."""

from alembic import op

revision = "5e2b9c4d7a31"
down_revision = "fc89a9b70a14"
branch_labels = None
depends_on = None

_CLEAR = "UPDATE public.record_choice_cache SET generation = generation + 1, java = NULL, bedrock = NULL"


def upgrade() -> None:
    op.execute(_CLEAR)


def downgrade() -> None:
    op.execute(_CLEAR)
