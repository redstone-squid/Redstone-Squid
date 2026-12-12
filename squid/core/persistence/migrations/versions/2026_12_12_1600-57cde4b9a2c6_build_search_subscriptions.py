"""Follow approved builds matching a saved catalogue search."""

from alembic import op

revision = "57cde4b9a2c6"
down_revision = "f99065d12bd7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE notification_subscriptions
          ADD COLUMN search_query text,
          DROP CONSTRAINT notification_subscriptions_kind_check,
          ADD CONSTRAINT notification_subscriptions_kind_check CHECK (
            kind IN ('creator', 'record', 'record_filter', 'build_search')),
          ADD CONSTRAINT notification_subscriptions_search_complete CHECK (
            (kind = 'build_search') = (search_query IS NOT NULL))
    """)
    op.execute("""
        CREATE UNIQUE INDEX notification_subscriptions_search_key
          ON notification_subscriptions (account_id, search_query)
          WHERE enabled AND search_query IS NOT NULL
    """)
    op.execute("""
        ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check,
          ADD CONSTRAINT notifications_kind_check CHECK (
            kind IN ('build_confirmed', 'build_denied', 'creator_build_confirmed', 'draft_shared',
                     'record_gained', 'record_retired', 'staff_build_submitted', 'search_match'))
    """)


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind = 'search_match'")
    op.execute("DELETE FROM notification_subscriptions WHERE kind = 'build_search'")
    op.execute("""
        ALTER TABLE notifications DROP CONSTRAINT notifications_kind_check,
          ADD CONSTRAINT notifications_kind_check CHECK (
            kind IN ('build_confirmed', 'build_denied', 'creator_build_confirmed', 'draft_shared',
                     'record_gained', 'record_retired', 'staff_build_submitted'))
    """)
    op.execute("""
        ALTER TABLE notification_subscriptions
          DROP COLUMN search_query,
          DROP CONSTRAINT notification_subscriptions_kind_check,
          ADD CONSTRAINT notification_subscriptions_kind_check CHECK (
            kind IN ('creator', 'record', 'record_filter'))
    """)
