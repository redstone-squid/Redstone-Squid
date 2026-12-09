"""Populate the canonical slug on indexed tag documents."""

from alembic import op

revision = "5837ac213fa0"
down_revision = "774b0e1ca632"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE search_documents AS d
           SET document_data = d.document_data || jsonb_build_object('slug', t.slug)
          FROM tag_definitions AS t
         WHERE d.resource_kind = 'metadata' AND d.source_key = 'tag:' || t.id
    """)


def downgrade() -> None:
    op.execute("UPDATE search_documents SET document_data = document_data - 'slug' WHERE source_key LIKE 'tag:%'")
