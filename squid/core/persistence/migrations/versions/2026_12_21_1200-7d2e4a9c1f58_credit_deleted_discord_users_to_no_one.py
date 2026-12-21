"""Credit builds by deleted Discord accounts to an unknown creator.

Discord gives every message from a deleted account the same author ID, 456226577798135808.
Build-log ingestion created an account with a public identity for that ID, so its credits,
758 of them across 777 builds, all appeared as one creator. The ID identifies no one, so
the identity goes and those credits become `unknown` credits, which name no one and belong
to no account. The account stays, because it is the submitter of record for those builds,
but its profile is hidden.

Two credits to no one with the same role on one build say nothing more than one does, so
the later one is removed and the build's positions are closed up.

This also adds the `common` kind, for designs that belong to no one in particular.

The downgrade cannot recover who the deleted accounts were, so it refuses to run while any
credit to no one remains.
"""

import sqlalchemy as sa
from alembic import op

revision = "7d2e4a9c1f58"
down_revision = "6b3d9e2f7a41"
branch_labels = None
depends_on = None

_DELETED_USER = "456226577798135808"
_KINDS = "kind IN ('name','discord','minecraft_java','minecraft_bedrock'{})"
_NO_ONE = (
    "kind NOT IN ('unknown','common') OR (subject IS NULL AND username IS NULL AND alias_id IS NULL"
    " AND account_id IS NULL AND proposed_account_id IS NULL)"
)


def upgrade() -> None:
    op.drop_constraint("build_credits_kind_valid", "build_credits", type_="check")
    op.create_check_constraint("build_credits_kind_valid", "build_credits", _KINDS.format(",'unknown','common'"))
    op.create_check_constraint("build_credits_no_one_reference", "build_credits", _NO_ONE)

    op.execute(
        sa.text("""
            UPDATE account_profiles SET hidden = true
            WHERE account_id IN (
                SELECT account_id FROM account_identities WHERE provider = 'discord' AND subject = :subject
            )
        """).bindparams(subject=_DELETED_USER)
    )
    op.execute(
        sa.text("DELETE FROM account_identities WHERE provider = 'discord' AND subject = :subject").bindparams(
            subject=_DELETED_USER
        )
    )

    # As in c6a923d9bc70, a data repair is not an edit anyone made to these builds.
    op.execute("ALTER TABLE build_credits DISABLE TRIGGER build_credits_capture_edit")
    op.execute("ALTER TABLE creator_aliases DISABLE TRIGGER creator_aliases_capture_edit")
    op.execute("CREATE TEMP TABLE repaired_credits(alias_id integer) ON COMMIT DROP")
    # The one credit without an ID still carries the name Discord shows for deleted accounts.
    op.execute(
        sa.text("""
            WITH repaired AS (
                UPDATE build_credits c SET kind = 'unknown', name = 'Unknown', username = NULL,
                    subject = NULL, alias_id = NULL, account_id = NULL, proposed_account_id = NULL,
                    account_source = 'automatic'
                FROM build_credits old
                WHERE old.id = c.id AND c.kind = 'discord'
                    AND (c.subject = :subject OR (c.subject IS NULL AND c.name = 'Deleted User'))
                RETURNING old.alias_id
            )
            INSERT INTO repaired_credits SELECT alias_id FROM repaired
        """).bindparams(subject=_DELETED_USER)
    )
    op.execute("""
        DELETE FROM build_credits later USING build_credits earlier
        WHERE later.build_id = earlier.build_id AND later.kind = 'unknown' AND earlier.kind = 'unknown'
            AND later.role = earlier.role AND later.display_role IS NOT DISTINCT FROM earlier.display_role
            AND later.position > earlier.position
    """)
    op.execute("""
        UPDATE build_credits c SET position = ranked.position
        FROM (
            SELECT id, row_number() OVER (PARTITION BY build_id ORDER BY position) - 1 AS position
            FROM build_credits
            WHERE build_id IN (SELECT build_id FROM build_credits WHERE kind = 'unknown')
        ) ranked
        WHERE c.id = ranked.id AND c.position <> ranked.position
    """)
    op.execute("""
        DELETE FROM creator_aliases a
        WHERE a.id IN (SELECT alias_id FROM repaired_credits)
            AND NOT EXISTS (SELECT FROM build_credits c WHERE c.alias_id = a.id)
    """)
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE creator_aliases ENABLE TRIGGER creator_aliases_capture_edit")
    op.execute("ALTER TABLE build_credits ENABLE TRIGGER build_credits_capture_edit")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM build_credits WHERE kind IN ('unknown', 'common')) THEN
            RAISE EXCEPTION 'Credits to no one have no earlier form; re-credit them first';
        END IF;
    END $$""")
    op.drop_constraint("build_credits_no_one_reference", "build_credits", type_="check")
    op.drop_constraint("build_credits_kind_valid", "build_credits", type_="check")
    op.create_check_constraint("build_credits_kind_valid", "build_credits", _KINDS.format(""))
