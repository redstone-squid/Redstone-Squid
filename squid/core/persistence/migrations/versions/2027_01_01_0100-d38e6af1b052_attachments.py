"""Keep original attachments independently of media processing."""

from alembic import op

revision = "d38e6af1b052"
down_revision = "a21cd647e803"
branch_labels = None
depends_on = None
compatible_with_parent = True


def upgrade() -> None:
    op.execute("""
        CREATE TABLE attachments (
            id uuid PRIMARY KEY,
            filename text NOT NULL,
            content_type text NOT NULL,
            object_key text NOT NULL UNIQUE,
            byte_size bigint NOT NULL CONSTRAINT attachments_size_positive CHECK (byte_size > 0),
            sha256 text NOT NULL CONSTRAINT attachments_sha256_check CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            source_message_id bigint,
            source_attachment_id bigint,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT attachments_id_sha256_key UNIQUE (id, sha256)
        )
    """)
    op.execute("""
        COMMENT ON TABLE attachments IS 'An original file shared by every draft or build referencing its source UUID.';

        ALTER TABLE media_uploads ADD COLUMN attachment_id uuid,
            ADD CONSTRAINT media_uploads_attachment_id_fkey FOREIGN KEY (attachment_id, source_sha256)
            REFERENCES attachments (id, sha256)
    """)


def downgrade() -> None:
    op.drop_column("media_uploads", "attachment_id")
    op.drop_table("attachments")
