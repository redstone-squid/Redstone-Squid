"""Drop translated title labels that the complete translated title already contains.

Revision ID: b52c8e4f1d07
Revises: d94e0b7c3a15
Create Date: 2026-12-28 20:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b52c8e4f1d07"
down_revision: str | Sequence[str] | None = "d94e0b7c3a15"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# Set to True only if the previous release can still read and write this schema.
compatible_with_parent = True


def upgrade() -> None:
    op.execute("SET LOCAL maintenance_work_mem = '512MB'")
    op.execute("SET LOCAL work_mem = '128MB'")
    # Parallel index builds take that memory from /dev/shm, which is only 256 MB in the database container.
    op.execute("SET LOCAL max_parallel_maintenance_workers = 0")
    op.execute("""
        DELETE FROM search_values label
        USING search_values heading, search_documents d
        WHERE d.id = label.document_id AND d.resource_kind IN ('record', 'build')
            AND label.field_name = 'title' AND label.locale <> 'en'
            AND heading.document_id = label.document_id AND heading.field_name = 'title'
            AND heading.locale = label.locale AND heading.ordinal < label.ordinal
            AND label.ordinal > 2 AND heading.ordinal <= 2
            AND strpos(heading.unit_sequence, label.unit_sequence) > 0
    """)
    # Rewrite the table without these rows and those of the record documents merged before.
    op.execute("ALTER TABLE search_values ALTER COLUMN field_name SET DATA TYPE text USING field_name || ''")
    op.execute("ANALYZE search_values")


def downgrade() -> None:
    """Leave the labels out. The previous release adds them when it next indexes a document."""
