"""Store private build favourites."""

from alembic import op

revision = "a84d2e0637bc"
down_revision = "3c07d658de91"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE build_favourites (
            account_id integer NOT NULL REFERENCES accounts ON DELETE CASCADE,
            build_id bigint NOT NULL REFERENCES builds ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (account_id, build_id)
        )
    """)
    op.execute(
        "CREATE INDEX ix_build_favourites_newest ON build_favourites (account_id, created_at DESC, build_id DESC)"
    )
    op.execute("CREATE INDEX ix_build_favourites_build_id ON build_favourites (build_id)")
    op.execute("COMMENT ON TABLE build_favourites IS 'A private build bookmark owned by an account.'")


def downgrade() -> None:
    op.drop_table("build_favourites")
