"""Keep handles and suggestions for public people who have no account.

Revision ID: d8a41c97e5b2
Revises: c46d1e8b0f72
Create Date: 2027-01-02 15:00:00

Profile links become public handles, and credit claims become one kind of suggestion about a creator. Claims filed
before they listed their credits get the credits staff would have reviewed.
"""

import re
from urllib.parse import urlsplit

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d8a41c97e5b2"
down_revision = "c46d1e8b0f72"
branch_labels = None
depends_on = None
compatible_with_parent = False

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
_YOUTUBE_CHANNEL = re.compile(r"/(@[^/]+|channel/UC[\w-]{22}|c/[^/]+|user/[^/]+)(?:/(?:featured|videos|about)?)?/?")
_GITHUB_USER = re.compile(r"/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/?")
_URLS = {"youtube": "https://www.youtube.com/", "github": "https://github.com/", "website": ""}

_KINDS = (
    "build_confirmed",
    "build_denied",
    "staff_build_submitted",
    "search_match",
    "creator_build_confirmed",
    "draft_shared",
    "record_gained",
    "record_retired",
    "case_update",
    "staff_case_reply",
    "record_alias_changed",
)

_FUNCTIONS = (
    r"""
CREATE OR REPLACE FUNCTION public.credit_creators(target_build_id bigint DEFAULT NULL)
RETURNS TABLE(build_id bigint, "position" smallint, creator_id integer, public_id uuid, account_id integer, published boolean, name text, role text)
LANGUAGE sql STABLE AS $$
    SELECT c.build_id, c.position, person.id, person.public_id, person.account_id,
        NOT person.hidden AND NOT person.provisional
            AND (c.creator_id IS NOT NULL OR COALESCE(i.is_public, h.is_public)),
        c.name, c.role
    FROM public.build_credits c
    LEFT JOIN public.account_identities i ON c.creator_id IS NULL AND c.creator_source = 'automatic'
        AND i.subject = c.subject AND i.provider = c.kind
    LEFT JOIN public.creators linked ON linked.account_id = i.account_id
    LEFT JOIN public.creator_handles h ON c.creator_id IS NULL AND c.creator_source = 'automatic'
        AND i.id IS NULL AND h.stable_id = c.subject AND h.platform = c.kind
    JOIN public.creators named ON named.id = COALESCE(c.creator_id, linked.id, h.creator_id)
    JOIN public.creators person ON person.id = COALESCE(named.canonical_id, named.id)
    WHERE target_build_id IS NULL OR c.build_id = target_build_id;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.account_creator_ids(target_account integer) RETURNS SETOF integer
    LANGUAGE sql STABLE
    AS $$
SELECT c.id FROM public.creators c WHERE c.account_id = target_account
UNION ALL
SELECT merged.id FROM public.creators c JOIN public.creators merged ON merged.canonical_id = c.id
WHERE c.account_id = target_account;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.enqueue_handle_credited_builds() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    old_row jsonb := to_jsonb(OLD);
    new_row jsonb := to_jsonb(NEW);
BEGIN
    PERFORM public.upsert_search_projection_request('build', credited.build_id::text, 'upsert')
    FROM (
        SELECT DISTINCT bc.build_id
        FROM public.build_credits bc
        JOIN (
            SELECT COALESCE(changed->>'provider', changed->>'platform') AS platform,
                COALESCE(changed->>'subject', changed->>'stable_id') AS stable_id
            FROM (VALUES (old_row), (new_row)) AS rows(changed)
        ) AS known ON bc.subject = known.stable_id AND bc.kind = known.platform
        ORDER BY bc.build_id
    ) AS credited;
    RETURN NULL;
END;
$$;
""",
)

_PREVIOUS_FUNCTIONS = (
    r"""
CREATE OR REPLACE FUNCTION public.credit_creators(target_build_id bigint DEFAULT NULL)
RETURNS TABLE(build_id bigint, "position" smallint, creator_id integer, public_id uuid, account_id integer, published boolean, name text, role text)
LANGUAGE sql STABLE AS $$
    SELECT c.build_id, c.position, COALESCE(reviewed.id, matched.id), COALESCE(reviewed.public_id, matched.public_id),
        COALESCE(reviewed.account_id, matched.account_id),
        COALESCE(NOT reviewed.hidden, NOT matched.hidden AND i.is_public), c.name, c.role
    FROM public.build_credits c
    LEFT JOIN public.creators reviewed ON reviewed.id = c.creator_id
    LEFT JOIN public.account_identities i ON c.creator_id IS NULL AND c.creator_source = 'automatic'
        AND i.subject = c.subject AND i.provider = c.kind
    LEFT JOIN public.creators matched ON matched.account_id = i.account_id
    WHERE (reviewed.id IS NOT NULL OR matched.id IS NOT NULL)
      AND (target_build_id IS NULL OR c.build_id = target_build_id);
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.account_creator_ids(target_account integer) RETURNS SETOF integer
    LANGUAGE sql STABLE
    AS $$
SELECT c.id FROM public.creators c WHERE c.account_id = target_account
UNION ALL
SELECT merged.id FROM public.creators c JOIN public.creators merged ON merged.merged_into_id = c.id
WHERE c.account_id = target_account;
$$;
""",
    r"""
CREATE OR REPLACE FUNCTION public.enqueue_identity_credited_builds() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    PERFORM public.upsert_search_projection_request('build', credited.build_id::text, 'upsert')
    FROM (
        SELECT DISTINCT bc.build_id
        FROM public.build_credits bc
        JOIN (VALUES (OLD.provider, OLD.subject), (NEW.provider, NEW.subject)) AS changed(provider, subject)
            ON bc.subject = changed.subject
            AND bc.kind = changed.provider
        ORDER BY bc.build_id
    ) AS credited;
    RETURN NULL;
END;
$$;
""",
)


def _handle(url: str) -> tuple[str, str, str | None, str]:
    """Platform, value, stable ID and key of a link, as `Handle.parse` read it when this was written."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host in _YOUTUBE_HOSTS and not parts.query and (channel := _YOUTUBE_CHANNEL.fullmatch(parts.path)):
        value = channel[1]
        stable = value.removeprefix("channel/") if value.startswith("channel/") else None
        return "youtube", value, stable, stable or value.casefold()
    if host in {"github.com", "www.github.com"} and (user := _GITHUB_USER.fullmatch(parts.path)):
        return "github", user[1], None, user[1].casefold()
    query = f"?{parts.query}" if parts.query else ""
    return "website", url, None, f"{parts.netloc.lower().removeprefix('www.')}{parts.path.rstrip('/')}{query}"


def _notification_kind(old: str, new: str) -> None:
    """Rename the kind of stored notifications, with the payload and deduplication key that name it."""
    op.drop_constraint("notifications_kind_check", "notifications", type_="check")
    key, renamed = old.removesuffix("_resolved"), new.removesuffix("_resolved")
    op.execute(f"""
        UPDATE notifications SET kind = '{new}',
            payload = (payload - '{key}') || jsonb_build_object('{renamed}', payload->'{key}'),
            source_key = replace(source_key, '\\:{key}\\:', '\\:{renamed}\\:')
        WHERE kind = '{old}'
    """)
    kinds = ", ".join(f"'{kind}'" for kind in (*_KINDS, new))
    op.create_check_constraint("notifications_kind_check", "notifications", f"kind IN ({kinds})")


def upgrade() -> None:
    op.add_column(
        "creators",
        sa.Column(
            "canonical_id",
            sa.Integer(),
            nullable=True,
            comment="The end of the chain of merges, or null when this creator is not merged.",
        ),
    )
    op.add_column(
        "creators",
        sa.Column(
            "provisional",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="Proposed by a suggestion nobody has approved yet, so only staff may see it.",
        ),
    )
    op.execute("UPDATE creators SET canonical_id = merged_into_id WHERE merged_into_id IS NOT NULL")
    op.create_foreign_key(
        "creators_canonical_id_fkey", "creators", "creators", ["canonical_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index("creators_canonical_idx", "creators", ["canonical_id"])
    op.create_check_constraint(
        "creators_merged_has_canonical", "creators", "(merged_into_id IS NULL) = (canonical_id IS NULL)"
    )
    op.create_check_constraint(
        "creators_account_is_not_provisional", "creators", "account_id IS NULL OR NOT provisional"
    )
    op.alter_column(
        "creators",
        "merged_into_id",
        comment="The creator this one was merged into, which may be merged too. Clearing it undoes the merge.",
    )
    op.create_table_comment(
        "creators",
        "A public person: their page and what it shows.\n\nEvery account has one until it is deleted, with the account's own public ID. Anyone else is unclaimed:\nmembers suggest changes to the page and staff settle them. A merged creator keeps its row, handles and\ncredits, which all resolve to `canonical_id`.",
    )
    op.alter_column(
        "build_credits",
        "creator_id",
        comment="The creator staff gave this credit to. Without one, `credit_creators` matches linked identities and handles.",
    )

    op.create_table(
        "creator_handles",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("creator_id", sa.Integer(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "stable_id",
            sa.Text(),
            nullable=True,
            comment="The platform's permanent ID. Credits naming it belong to this creator.",
        ),
        sa.Column(
            "key", sa.Text(), nullable=False, comment="What two spellings of the same handle share (`Handle.key`)."
        ),
        sa.Column("label", sa.Text(), nullable=True, comment="The name the owner gave a link."),
        sa.Column(
            "is_public",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
            comment="Whether anyone may see it. Staff-only handles attribute no credits publicly.",
        ),
        sa.Column("position", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "platform IN ('discord', 'java', 'bedrock', 'youtube', 'github', 'website')",
            name="creator_handles_platform_check",
        ),
        sa.CheckConstraint("char_length(value) BETWEEN 1 AND 2048", name="creator_handles_value_length"),
        sa.CheckConstraint("label IS NULL OR char_length(label) BETWEEN 1 AND 32", name="creator_handles_label_length"),
        sa.ForeignKeyConstraint(
            ["creator_id"], ["creators.id"], name="creator_handles_creator_id_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("creator_handles_pkey")),
        sa.UniqueConstraint("creator_id", "platform", "key", name="creator_handles_creator_key"),
        sa.UniqueConstraint("platform", "stable_id", name="creator_handles_platform_stable_id_key"),
        comment="Where a creator can be found elsewhere, as far as anyone has said.\n\nA linked `AccountIdentity` is already a verified handle and has no row here, so nothing can disagree\nwith it. Linking one removes the row it confirms.",
    )
    op.create_index("creator_handles_key_idx", "creator_handles", ["platform", "key"], unique=False)
    op.create_table(
        "removed_creator_handles",
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("digest", name=op.f("removed_creator_handles_pkey")),
        comment="A handle its owner asked us to remove, kept only as a keyed digest so nobody can suggest it again.",
    )
    op.create_table(
        "creator_suggestions",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column(
            "creator_id",
            sa.Integer(),
            nullable=True,
            comment="The creator to change. Null once a rejected new creator, or a deleted account's, is gone.",
        ),
        sa.Column(
            "display_name",
            sa.Text(),
            nullable=True,
            comment="A new creator's name, or a better one for an existing creator.",
        ),
        sa.Column(
            "handles", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column(
            "removed_handles",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "selected_credits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
            comment="Credits to give the creator, by ID, with the owner each had when this was filed.",
        ),
        sa.Column(
            "approved_credit_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "merge_creator_id",
            sa.Integer(),
            nullable=True,
            comment="Another page about the same person, to merge into `creator_id`.",
        ),
        sa.Column(
            "source",
            sa.Text(),
            server_default="",
            nullable=False,
            comment="Where the suggester learned this: a link or a short explanation.",
        ),
        sa.Column(
            "build_id", sa.BigInteger(), nullable=True, comment="The build whose submission came with this suggestion."
        ),
        sa.Column("suggested_by_account_id", sa.Integer(), nullable=True),
        sa.Column(
            "owner_agreed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the owner of the claimed page in a merge said both pages are theirs.",
        ),
        sa.Column(
            "from_link",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="The account linked an ID the other page already had, so its owner settles this without review.",
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_account_id", sa.Integer(), nullable=True),
        sa.Column(
            "undone_at", sa.DateTime(timezone=True), nullable=True, comment="When staff undid the merge this approved."
        ),
        sa.Column("undone_by_account_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("(status = 'pending') = (resolved_at IS NULL)", name="creator_suggestions_resolved"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="creator_suggestions_status_check"),
        sa.CheckConstraint("char_length(source) <= 1000", name="creator_suggestions_source_length"),
        sa.CheckConstraint("merge_creator_id <> creator_id", name="creator_suggestions_merges_another"),
        sa.ForeignKeyConstraint(
            ["build_id"], ["builds.id"], name="creator_suggestions_build_id_fkey", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["creator_id"], ["creators.id"], name="creator_suggestions_creator_id_fkey", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["merge_creator_id"], ["creators.id"], name="creator_suggestions_merge_creator_id_fkey", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_account_id"],
            ["accounts.id"],
            name="creator_suggestions_resolved_by_fkey",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["suggested_by_account_id"],
            ["accounts.id"],
            name="creator_suggestions_suggested_by_fkey",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["undone_by_account_id"], ["accounts.id"], name="creator_suggestions_undone_by_fkey", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("creator_suggestions_pkey")),
        comment="A change to a creator: who asked for it, why, and what staff decided.\n\nStaff edits are filed already approved, so a creator's approved suggestions are its history. One\nsuggestion can change several things: staff decide each handle and credit separately.",
    )
    op.create_index("creator_suggestions_build_idx", "creator_suggestions", ["build_id"], unique=False)
    op.create_index("creator_suggestions_creator_idx", "creator_suggestions", ["creator_id"], unique=False)
    op.create_index("creator_suggestions_merge_creator_idx", "creator_suggestions", ["merge_creator_id"], unique=False)
    op.create_index(
        "creator_suggestions_pending_idx",
        "creator_suggestions",
        ["created_at", "id"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "creator_suggestions_resolved_by_idx", "creator_suggestions", ["resolved_by_account_id"], unique=False
    )
    op.create_index(
        "creator_suggestions_suggested_by_idx", "creator_suggestions", ["suggested_by_account_id"], unique=False
    )
    op.create_index("creator_suggestions_undone_by_idx", "creator_suggestions", ["undone_by_account_id"], unique=False)

    connection = op.get_bind()
    links = connection.execute(
        sa.text("""
            SELECT c.id, link->>'label', link->>'url', position - 1
            FROM creators c CROSS JOIN LATERAL jsonb_array_elements(c.links) WITH ORDINALITY AS l(link, position)
            ORDER BY c.id, position
        """)
    ).all()
    for creator_id, label, url, position in links:
        platform, value, stable_id, key = _handle(url)
        connection.execute(
            # Only one page keeps a channel two people list, and one link to a page listed twice.
            sa.text("""
                INSERT INTO creator_handles (creator_id, platform, value, stable_id, key, label, position)
                VALUES (:creator_id, :platform, :value, :stable_id, :key, :label, :position) ON CONFLICT DO NOTHING
            """),
            {
                "creator_id": creator_id,
                "platform": platform,
                "value": value,
                "stable_id": stable_id,
                "key": key,
                "label": label,
                "position": position,
            },
        )
    op.drop_constraint("creators_links_shape", "creators", type_="check")
    op.drop_column("creators", "links")

    op.execute("""
        INSERT INTO creator_suggestions (id, creator_id, selected_credits, approved_credit_ids, suggested_by_account_id,
            status, resolved_at, resolved_by_account_id, created_at)
        OVERRIDING SYSTEM VALUE
        SELECT claim.id, own.id, COALESCE(selected.credits, '{}'::jsonb), claim.approved_credit_ids, claim.account_id,
            claim.status, claim.resolved_at, claim.resolved_by_account_id, claim.created_at
        FROM creator_alias_claims claim
        JOIN credited_names n ON n.id = claim.name_id
        LEFT JOIN creators own ON own.account_id = claim.account_id
        LEFT JOIN LATERAL (
            SELECT jsonb_object_agg(item.key, item.value || jsonb_build_object('name', COALESCE(c.name, n.name))) AS credits
            FROM jsonb_each(claim.selected_credits) item LEFT JOIN build_credits c ON c.id = item.key::uuid
        ) selected ON true
    """)
    op.execute(
        "SELECT setval(pg_get_serial_sequence('creator_suggestions', 'id'), (SELECT max(id) FROM creator_suggestions))"
    )
    for function in _FUNCTIONS[:2]:
        op.execute(function)
    op.execute("""
        UPDATE creator_suggestions s SET selected_credits = (
            SELECT COALESCE(jsonb_object_agg(c.id, jsonb_build_object(
                'build_id', c.build_id, 'name', c.name, 'creator_id', owner.creator_id)), '{}'::jsonb)
            FROM creator_alias_claims claim
            JOIN build_credits c ON c.name_id = claim.name_id
            JOIN builds b ON b.id = c.build_id AND b.submission_status = 1
            LEFT JOIN credit_creators() owner ON owner.build_id = c.build_id AND owner.position = c.position
            WHERE claim.id = s.id AND owner.creator_id IS DISTINCT FROM s.creator_id
        )
        WHERE s.status = 'pending' AND s.selected_credits = '{}'::jsonb
    """)
    op.execute("""
        UPDATE creator_suggestions SET status = 'rejected', resolved_at = now()
        WHERE status = 'pending' AND selected_credits = '{}'::jsonb
    """)
    op.drop_table("creator_alias_claims")
    op.execute("""
        UPDATE domain_events SET event_type = 'creator_suggestion.resolved', aggregate_kind = 'creator_suggestion'
        WHERE event_type = 'credit_claim.resolved'
    """)
    _notification_kind("claim_resolved", "suggestion_resolved")

    op.execute("DROP TRIGGER account_identities_enqueue_credited_builds ON account_identities")
    op.execute("DROP FUNCTION public.enqueue_identity_credited_builds()")
    op.execute(_FUNCTIONS[2])
    op.execute("""
        CREATE TRIGGER account_identities_enqueue_credited_builds
            AFTER INSERT OR DELETE OR UPDATE OF account_id, provider, subject, is_public ON public.account_identities
            FOR EACH ROW EXECUTE FUNCTION public.enqueue_handle_credited_builds()
    """)
    op.execute("""
        CREATE TRIGGER creator_handles_enqueue_credited_builds
            AFTER INSERT OR DELETE OR UPDATE OF creator_id, platform, stable_id, is_public ON public.creator_handles
            FOR EACH ROW EXECUTE FUNCTION public.enqueue_handle_credited_builds()
    """)


def downgrade() -> None:
    """Restore links and the credit claims accounts made for themselves. Other suggestions and handles are lost."""
    op.execute("DROP TRIGGER account_identities_enqueue_credited_builds ON account_identities")
    op.execute("DROP TRIGGER creator_handles_enqueue_credited_builds ON creator_handles")
    op.execute("DROP FUNCTION public.enqueue_handle_credited_builds()")
    for function in _PREVIOUS_FUNCTIONS:
        op.execute(function)
    op.execute("""
        CREATE TRIGGER account_identities_enqueue_credited_builds
            AFTER INSERT OR DELETE OR UPDATE OF account_id, provider, subject, is_public ON public.account_identities
            FOR EACH ROW EXECUTE FUNCTION public.enqueue_identity_credited_builds()
    """)
    _notification_kind("suggestion_resolved", "claim_resolved")
    op.execute("""
        UPDATE domain_events SET event_type = 'credit_claim.resolved', aggregate_kind = 'credit_claim'
        WHERE event_type = 'creator_suggestion.resolved'
    """)
    op.create_table(
        "creator_alias_claims",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_account_id", sa.Integer(), nullable=True),
        sa.Column(
            "selected_credits",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
            comment="Credit IDs selected at filing and the effective owners staff will review.",
        ),
        sa.Column(
            "approved_credit_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="creator_alias_claims_status_check"),
        sa.CheckConstraint(
            "(status = 'pending') = (resolved_at IS NULL)", name="creator_alias_claims_resolution_complete"
        ),
        sa.ForeignKeyConstraint(
            ["name_id"], ["credited_names.id"], name="creator_alias_claims_name_id_fkey", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name="creator_alias_claims_account_id_fkey", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_account_id"],
            ["accounts.id"],
            name="creator_alias_claims_resolved_by_account_id_fkey",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="creator_alias_claims_pkey"),
        comment="An account's request to be credited under a creator alias.",
    )
    op.create_index("creator_alias_claims_account_idx", "creator_alias_claims", ["account_id"])
    op.create_index("creator_alias_claims_resolved_by_idx", "creator_alias_claims", ["resolved_by_account_id"])
    op.execute("""
        INSERT INTO creator_alias_claims (id, name_id, account_id, status, resolved_at, resolved_by_account_id,
            selected_credits, approved_credit_ids, created_at)
        SELECT s.id, c.name_id, s.suggested_by_account_id, s.status, s.resolved_at, s.resolved_by_account_id,
            (SELECT jsonb_object_agg(item.key, item.value - 'name') FROM jsonb_each(s.selected_credits) item),
            s.approved_credit_ids, s.created_at
        FROM creator_suggestions s
        JOIN creators own ON own.id = s.creator_id AND own.account_id = s.suggested_by_account_id
        JOIN LATERAL (
            SELECT min(b.name_id) AS name_id FROM jsonb_object_keys(s.selected_credits) key
            JOIN build_credits b ON b.id = key::uuid
        ) c ON c.name_id IS NOT NULL
    """)
    op.execute(
        "SELECT setval(pg_get_serial_sequence('creator_alias_claims', 'id'), (SELECT max(id) FROM creator_alias_claims))"
    )
    op.add_column(
        "creators",
        sa.Column(
            "links",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
            comment="Published links, stored as a JSON array. Replace the tuple when editing links.",
        ),
    )
    connection = op.get_bind()
    for platform, prefix in _URLS.items():
        connection.execute(
            sa.text("""
                UPDATE creators c SET links = (c.links || found.links) FROM (
                    SELECT creator_id, jsonb_agg(jsonb_build_object('label', COALESCE(label, left(value, 32)),
                        'url', CAST(:prefix AS text) || value) ORDER BY position, id) AS links
                    FROM creator_handles WHERE platform = :platform AND is_public GROUP BY creator_id
                ) found WHERE found.creator_id = c.id AND jsonb_array_length(c.links || found.links) <= 10
            """),
            {"prefix": prefix, "platform": platform},
        )
    op.create_check_constraint(
        "creators_links_shape", "creators", "jsonb_typeof(links) = 'array' AND jsonb_array_length(links) <= 10"
    )
    for table in ("creator_suggestions", "removed_creator_handles", "creator_handles"):
        op.drop_table(table)
    # Nothing but a suggestion explained these, and a creator without an account was always merged.
    op.execute("DELETE FROM creators WHERE account_id IS NULL AND merged_into_id IS NULL")
    op.execute("UPDATE creators SET merged_into_id = canonical_id WHERE canonical_id IS NOT NULL")
    op.drop_constraint("creators_account_is_not_provisional", "creators", type_="check")
    op.drop_constraint("creators_merged_has_canonical", "creators", type_="check")
    op.drop_index("creators_canonical_idx", "creators")
    op.drop_column("creators", "provisional")
    op.drop_column("creators", "canonical_id")
    op.alter_column(
        "creators",
        "merged_into_id",
        comment="The creator this one was merged into, which is never itself merged.",
    )
    op.create_table_comment(
        "creators",
        "A public person: their page and what it shows.\n\nEvery account has one until it is deleted, with the account's own public ID. "
        "A creator without an account was merged\ninto another, and keeps its row so that old links lead to the survivor.",
    )
    op.alter_column(
        "build_credits",
        "creator_id",
        comment="The creator staff gave this credit to. Without one, `credit_creators` matches linked identities.",
    )
