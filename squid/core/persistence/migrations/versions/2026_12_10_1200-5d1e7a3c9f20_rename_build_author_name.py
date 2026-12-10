"""Rename the stored build `author_name` to `given_name` in search documents and notifications."""

from alembic import op

revision = "5d1e7a3c9f20"
down_revision = "192df4c8a9b0"
branch_labels = None
depends_on = None


def _rename(old: str, new: str) -> None:
    op.execute(f"""
        UPDATE search_documents
        SET document_data = (document_data - '{old}') || jsonb_build_object('{new}', document_data -> '{old}')
        WHERE document_data ? '{old}'
    """)
    op.execute(f"""
        UPDATE notifications
        SET payload = jsonb_set(
            payload,
            '{{build_snapshot}}',
            ((payload -> 'build_snapshot') - '{old}')
                || jsonb_build_object('{new}', payload -> 'build_snapshot' -> '{old}')
        )
        WHERE payload -> 'build_snapshot' ? '{old}'
    """)


def upgrade() -> None:
    _rename("author_name", "given_name")


def downgrade() -> None:
    _rename("given_name", "author_name")
