"""Follow a record title in one scope.

A record follow named a version-scoped record. It now names the title, which keeps
its all-time record's ID, and the scope it watches: `all_time`, an alias name, or a
release ID. A follow of a release record watches the alias that targets the release,
preferring `up_to_date`, or else the release itself. Follows that now coincide keep
only the oldest enabled.
"""

from alembic import op

revision = "d4a8c2e61b9f"
down_revision = "9c3e5a1f7b24"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX notification_subscriptions_record_key")
    op.execute("ALTER TABLE notification_subscriptions ADD COLUMN record_scope text")
    op.execute(
        "COMMENT ON COLUMN notification_subscriptions.record_scope IS "
        "'all_time, an alias name or a release ID; set for record follows.'"
    )
    # Titles take their all-time record's ID, or the lowest ID among their records.
    op.execute(
        """
        UPDATE notification_subscriptions s
        SET record_id = (
                SELECT t.id FROM record_titles t
                WHERE t.build_kind = r.build_kind
                  AND t.category_key = r.category_key
                  AND t.base_title = r.base_title
                ORDER BY t.version_id IS NOT NULL, t.id
                LIMIT 1
            ),
            record_scope = CASE
                WHEN r.version_id IS NULL THEN 'all_time'
                ELSE COALESCE(
                    (SELECT a.name FROM record_version_aliases a
                     JOIN versions v ON v.id = r.version_id AND v.edition = a.edition
                     WHERE a.version_id = r.version_id
                     ORDER BY a.name <> 'up_to_date', a.name
                     LIMIT 1),
                    r.version_id::text
                )
            END
        FROM record_titles r
        WHERE r.id = s.record_id
        """
    )
    op.execute(
        """
        UPDATE notification_subscriptions s SET enabled = false
        WHERE s.enabled AND s.record_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM notification_subscriptions o
            WHERE o.enabled AND o.account_id = s.account_id AND o.record_id = s.record_id
              AND o.record_scope = s.record_scope AND o.id < s.id
        )
        """
    )
    op.create_check_constraint(
        "notification_subscriptions_record_scope_complete",
        "notification_subscriptions",
        "(record_id IS NULL) = (record_scope IS NULL)",
    )
    op.execute(
        "CREATE UNIQUE INDEX notification_subscriptions_record_key ON notification_subscriptions "
        "(account_id, record_id, record_scope) WHERE enabled AND record_id IS NOT NULL"
    )


def downgrade() -> None:
    # Scoped follows of one title collapse to its all-time record.
    op.execute("DROP INDEX notification_subscriptions_record_key")
    op.drop_constraint("notification_subscriptions_record_scope_complete", "notification_subscriptions")
    op.execute(
        """
        UPDATE notification_subscriptions s SET enabled = false
        WHERE s.enabled AND s.record_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM notification_subscriptions o
            WHERE o.enabled AND o.account_id = s.account_id AND o.record_id = s.record_id AND o.id < s.id
        )
        """
    )
    op.execute("ALTER TABLE notification_subscriptions DROP COLUMN record_scope")
    op.execute(
        "CREATE UNIQUE INDEX notification_subscriptions_record_key ON notification_subscriptions "
        "(account_id, record_id) WHERE enabled AND record_id IS NOT NULL"
    )
