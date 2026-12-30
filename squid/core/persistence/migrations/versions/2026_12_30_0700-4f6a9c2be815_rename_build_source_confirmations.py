"""Rename lineage confirmations to source confirmations.

A creator confirms the build theirs is based on, not its whole lineage.

Revision ID: 4f6a9c2be815
Revises: e8b4d06a71c3
Create Date: 2026-12-30 07:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "4f6a9c2be815"
down_revision: str | Sequence[str] | None = "e8b4d06a71c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = False


def upgrade() -> None:
    _rename("build_lineage_confirmations", "build_source_confirmations")


def downgrade() -> None:
    _rename("build_source_confirmations", "build_lineage_confirmations")


def _rename(old: str, new: str) -> None:
    op.rename_table(old, new)
    for constraint in ("pkey", "account_id_fkey", "build_id_fkey"):
        op.execute(f"ALTER TABLE public.{new} RENAME CONSTRAINT {old}_{constraint} TO {new}_{constraint}")
    op.execute(f"ALTER INDEX public.{old}_account_idx RENAME TO {new}_account_idx")
