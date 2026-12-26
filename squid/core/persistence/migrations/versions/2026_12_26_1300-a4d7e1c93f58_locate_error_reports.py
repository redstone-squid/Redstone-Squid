"""Record the failing source line and release on error reports."""

import sqlalchemy as sa
from alembic import op

revision = "a4d7e1c93f58"
down_revision = "e7a2c5d90b16"
branch_labels = None
depends_on = None

_ORIGIN = "What started the failed work: a command, a screen's control, a route, a job or a logger."
_OLD_ORIGIN = "The command name, route, or job the failure came from, when the surface knows it."


def upgrade() -> None:
    op.add_column(
        "error_reports",
        sa.Column(
            "failed_at", sa.Text(), comment="The application source line that failed, as `path:line in function`."
        ),
    )
    op.add_column(
        "error_reports",
        sa.Column(
            "release",
            sa.Text(),
            comment="The commit the failing process was built from. Absent outside release images.",
        ),
    )
    op.alter_column("error_reports", "origin", comment=_ORIGIN, existing_comment=_OLD_ORIGIN)


def downgrade() -> None:
    op.alter_column("error_reports", "origin", comment=_OLD_ORIGIN, existing_comment=_ORIGIN)
    op.drop_column("error_reports", "release")
    op.drop_column("error_reports", "failed_at")
