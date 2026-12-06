"""Describe catalogue reports as filed by visitors, who may now be signed out.

Revision ID: f1d3b7a92c48
Revises: e7c2a9d41f36
"""

from alembic import op

revision = "f1d3b7a92c48"
down_revision = "e7c2a9d41f36"
branch_labels = None
depends_on = None

_RETAINED = "that a published build is wrong or that another build should hold a record, retained after review."


def upgrade() -> None:
    op.create_table_comment("catalogue_reports", f"A visitor's report {_RETAINED}")


def downgrade() -> None:
    op.create_table_comment("catalogue_reports", f"A member's report {_RETAINED}")
