"""Drop name-level ownership from creator aliases.

Credits have been owned one by one since `c6a923d9bc70`. The alias columns only kept
earlier name claims as evidence, and nothing reads them now.
"""

from alembic_utils.pg_function import PGFunction

import sqlalchemy as sa
from alembic import op

revision: str = "b3d58e1f7a24"
down_revision: str | None = "3f917bc84d62"
branch_labels: str | None = None
depends_on: str | None = None

_CAPTURE = "CREATE FUNCTION public.capture_build_edit_trigger() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    old_value jsonb;\n    new_value jsonb;\n    ignored text[] := ARRAY[]::text[];\n    build_ids bigint[];\n    target bigint;\nBEGIN\n    IF TG_OP = 'TRUNCATE' THEN\n        RAISE EXCEPTION 'Use DELETE inside a build editing scope instead of TRUNCATE' USING ERRCODE = '55000';\n    END IF;\n    old_value := CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE to_jsonb(OLD) END;\n    new_value := CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE to_jsonb(NEW) END;\n    IF TG_TABLE_NAME = 'builds' THEN\n        ignored := ARRAY['embedding', 'locked_at', 'lock_token', 'lock_expires_at', 'revision', 'edited_time'];\n    ELSIF TG_TABLE_NAME = 'build_tag_assignments' THEN\n        ignored := ARRAY['created_at', 'updated_at'];\n    ELSIF TG_TABLE_NAME = 'build_schematics' THEN\n        -- The history contract retains attachment/publication metadata, not recomputable analyses.\n        SELECT jsonb_object_agg(key, value) INTO old_value FROM jsonb_each(old_value)\n        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',\n            'uploaded_by_account_id','visibility','license_code','rights_attested_at',\n            'rights_attested_by_account_id','published_at','withdrawn_at']);\n        SELECT jsonb_object_agg(key, value) INTO new_value FROM jsonb_each(new_value)\n        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',\n            'uploaded_by_account_id','visibility','license_code','rights_attested_at',\n            'rights_attested_by_account_id','published_at','withdrawn_at']);\n    ELSIF TG_TABLE_NAME = 'creator_aliases' THEN\n        ignored := ARRAY['normalized_name','created_at'];\n    END IF;\n    IF (old_value - ignored) IS NOT DISTINCT FROM (new_value - ignored) THEN\n        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;\n    END IF;\n    IF TG_TABLE_NAME = 'creator_aliases' THEN\n        SELECT array_agg(build_id ORDER BY build_id) INTO build_ids FROM public.build_credits\n        WHERE alias_id IN ((old_value->>'id')::bigint, (new_value->>'id')::bigint);\n    ELSIF TG_TABLE_NAME = 'versions' THEN\n        SELECT array_agg(build_id ORDER BY build_id) INTO build_ids FROM public.build_versions\n        WHERE version_id IN ((old_value->>'id')::bigint, (new_value->>'id')::bigint);\n    ELSIF TG_TABLE_NAME = 'builds' THEN\n        build_ids := ARRAY[(old_value->>'id')::bigint, (new_value->>'id')::bigint];\n    ELSE\n        build_ids := ARRAY[(old_value->>'build_id')::bigint, (new_value->>'build_id')::bigint];\n    END IF;\n    FOR target IN SELECT DISTINCT value FROM unnest(build_ids) AS value WHERE value IS NOT NULL ORDER BY value LOOP\n        PERFORM public.capture_build_edit(target);\n    END LOOP;\n    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;\nEND;\n$$;"
_OLD_CAPTURE = "CREATE FUNCTION public.capture_build_edit_trigger() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    old_value jsonb;\n    new_value jsonb;\n    ignored text[] := ARRAY[]::text[];\n    build_ids bigint[];\n    target bigint;\nBEGIN\n    IF TG_OP = 'TRUNCATE' THEN\n        RAISE EXCEPTION 'Use DELETE inside a build editing scope instead of TRUNCATE' USING ERRCODE = '55000';\n    END IF;\n    old_value := CASE WHEN TG_OP = 'INSERT' THEN NULL ELSE to_jsonb(OLD) END;\n    new_value := CASE WHEN TG_OP = 'DELETE' THEN NULL ELSE to_jsonb(NEW) END;\n    IF TG_TABLE_NAME = 'builds' THEN\n        ignored := ARRAY['embedding', 'locked_at', 'lock_token', 'lock_expires_at', 'revision', 'edited_time'];\n    ELSIF TG_TABLE_NAME = 'build_tag_assignments' THEN\n        ignored := ARRAY['created_at', 'updated_at'];\n    ELSIF TG_TABLE_NAME = 'build_schematics' THEN\n        -- The history contract retains attachment/publication metadata, not recomputable analyses.\n        SELECT jsonb_object_agg(key, value) INTO old_value FROM jsonb_each(old_value)\n        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',\n            'uploaded_by_account_id','visibility','license_code','rights_attested_at',\n            'rights_attested_by_account_id','published_at','withdrawn_at']);\n        SELECT jsonb_object_agg(key, value) INTO new_value FROM jsonb_each(new_value)\n        WHERE key = ANY(ARRAY['id','build_id','file_sha256','is_primary','original_filename',\n            'uploaded_by_account_id','visibility','license_code','rights_attested_at',\n            'rights_attested_by_account_id','published_at','withdrawn_at']);\n    ELSIF TG_TABLE_NAME = 'creator_aliases' THEN\n        ignored := ARRAY['normalized_name','claimed_at','claim_method','created_at'];\n    END IF;\n    IF (old_value - ignored) IS NOT DISTINCT FROM (new_value - ignored) THEN\n        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;\n    END IF;\n    IF TG_TABLE_NAME = 'creator_aliases' THEN\n        SELECT array_agg(build_id ORDER BY build_id) INTO build_ids FROM public.build_credits\n        WHERE alias_id IN ((old_value->>'id')::bigint, (new_value->>'id')::bigint);\n    ELSIF TG_TABLE_NAME = 'versions' THEN\n        SELECT array_agg(build_id ORDER BY build_id) INTO build_ids FROM public.build_versions\n        WHERE version_id IN ((old_value->>'id')::bigint, (new_value->>'id')::bigint);\n    ELSIF TG_TABLE_NAME = 'builds' THEN\n        build_ids := ARRAY[(old_value->>'id')::bigint, (new_value->>'id')::bigint];\n    ELSE\n        build_ids := ARRAY[(old_value->>'build_id')::bigint, (new_value->>'build_id')::bigint];\n    END IF;\n    FOR target IN SELECT DISTINCT value FROM unnest(build_ids) AS value WHERE value IS NOT NULL ORDER BY value LOOP\n        PERFORM public.capture_build_edit(target);\n    END LOOP;\n    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;\nEND;\n$$;"


def upgrade() -> None:
    op.replace_entity(PGFunction.from_sql(_CAPTURE))
    op.drop_index("creator_aliases_account_idx", table_name="creator_aliases")
    for constraint in (
        "creator_aliases_claim_complete",
        "creator_aliases_claim_method_complete",
        "creator_aliases_claim_method_check",
    ):
        op.drop_constraint(constraint, "creator_aliases", type_="check")
    op.drop_constraint("creator_aliases_account_id_fkey", "creator_aliases", type_="foreignkey")
    for column in ("account_id", "claimed_at", "claim_method"):
        op.drop_column("creator_aliases", column)


def downgrade() -> None:
    op.add_column("creator_aliases", sa.Column("account_id", sa.Integer(), nullable=True))
    op.add_column("creator_aliases", sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("creator_aliases", sa.Column("claim_method", sa.Text(), nullable=True))
    op.create_foreign_key(
        "creator_aliases_account_id_fkey", "creator_aliases", "accounts", ["account_id"], ["id"], ondelete="SET NULL"
    )
    op.create_check_constraint(
        "creator_aliases_claim_complete", "creator_aliases", "(account_id IS NULL) = (claimed_at IS NULL)"
    )
    op.create_check_constraint(
        "creator_aliases_claim_method_complete", "creator_aliases", "(account_id IS NULL) = (claim_method IS NULL)"
    )
    op.create_check_constraint(
        "creator_aliases_claim_method_check",
        "creator_aliases",
        "claim_method IS NULL OR claim_method IN ('verified_ign', 'staff_approved', 'migrated')",
    )
    op.create_index("creator_aliases_account_idx", "creator_aliases", ["account_id"])
    op.replace_entity(PGFunction.from_sql(_OLD_CAPTURE))
