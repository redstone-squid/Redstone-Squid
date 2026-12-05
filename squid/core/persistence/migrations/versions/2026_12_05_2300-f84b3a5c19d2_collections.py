"""Create ordered catalogue collections."""

from alembic import op

revision = "f84b3a5c19d2"
down_revision = "8d0f4a6c2b71"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE collections (
	id UUID NOT NULL,
	owner_account_id INTEGER NOT NULL,
	title TEXT NOT NULL,
	public BOOLEAN NOT NULL,
	revision INTEGER NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT collections_pkey PRIMARY KEY (id),
	CONSTRAINT collections_title_length CHECK (length(btrim(title)) BETWEEN 1 AND 160),
	CONSTRAINT collections_owner_account_id_fkey FOREIGN KEY(owner_account_id) REFERENCES accounts (id) ON DELETE CASCADE
)
""")
    op.execute("""
CREATE INDEX ix_collections_owner_account_id ON collections (owner_account_id)
""")
    op.execute("COMMENT ON TABLE collections IS 'An account''s ordered catalogue collection.'")
    op.execute("""
CREATE TABLE collection_entries (
	id UUID NOT NULL,
	collection_id UUID NOT NULL,
	position INTEGER NOT NULL,
	note TEXT,
	build_id BIGINT,
	record_id BIGINT,
	creator_id INTEGER,
	tag_id BIGINT,
	CONSTRAINT collection_entries_pkey PRIMARY KEY (id),
	CONSTRAINT collection_entries_target CHECK (num_nonnulls(build_id, record_id, creator_id, tag_id) = 1),
	CONSTRAINT collection_entries_order UNIQUE (collection_id, position) DEFERRABLE INITIALLY DEFERRED,
	CONSTRAINT collection_entries_collection_id_fkey FOREIGN KEY(collection_id) REFERENCES collections (id) ON DELETE CASCADE,
	CONSTRAINT collection_entries_build_id_fkey FOREIGN KEY(build_id) REFERENCES builds (id) ON DELETE CASCADE,
	CONSTRAINT collection_entries_record_id_fkey FOREIGN KEY(record_id) REFERENCES record_timeline_titles (id) ON DELETE CASCADE,
	CONSTRAINT collection_entries_creator_id_fkey FOREIGN KEY(creator_id) REFERENCES accounts (id) ON DELETE CASCADE,
	CONSTRAINT collection_entries_tag_id_fkey FOREIGN KEY(tag_id) REFERENCES tag_definitions (id) ON DELETE CASCADE
)
""")
    op.execute("""
CREATE INDEX ix_collection_entries_build_id ON collection_entries (build_id)
""")
    op.execute("""
CREATE INDEX ix_collection_entries_creator_id ON collection_entries (creator_id)
""")
    op.execute("""
CREATE INDEX ix_collection_entries_record_id ON collection_entries (record_id)
""")
    op.execute("""
CREATE INDEX ix_collection_entries_tag_id ON collection_entries (tag_id)
""")
    op.execute("COMMENT ON TABLE collection_entries IS 'One position and note referring to a single catalogue object.'")


def downgrade() -> None:
    op.drop_table("collection_entries")
    op.drop_table("collections")
