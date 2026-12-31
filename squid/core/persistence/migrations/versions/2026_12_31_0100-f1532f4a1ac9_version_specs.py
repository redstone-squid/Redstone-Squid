"""Store edition ranges separately from unresolved source wording."""

from pathlib import Path

from alembic import op

revision = "f1532f4a1ac9"
down_revision = "b7c3e18d5a94"
branch_labels = None
depends_on = None
compatible_with_parent = False

_SQL = Path(__file__).parents[1] / "sql"

# Immutable build history and signed finalization inputs are decoded at read time.
_DOCUMENTS = {
    "submission_drafts": ("answers", "edit_source", "preparation_issues", "source_issues"),
    "staged_build_edits": ("answers",),
    "submission_revision_proposals": ("spec", "before", "after"),
    "build_vote_sessions": ("changes", "proposal_patch"),
    "build_submissions": ("content",),
    "submission_inference_runs": ("candidates",),
}


def upgrade() -> None:
    op.alter_column("builds", "version_spec", new_column_name="unresolved_versions")
    op.alter_column("builds", "release_declaration", new_column_name="version_spec")
    _rewrite("after", "version_spec", '{"java": {}}')


def downgrade() -> None:
    op.alter_column("builds", "version_spec", new_column_name="release_declaration")
    op.alter_column("builds", "unresolved_versions", new_column_name="version_spec")
    _rewrite("before", "release_declaration", '{"editions":[{"edition":"Java","claims":[]}]}')


def _rewrite(direction: str, column: str, default: str) -> None:
    op.execute(_CONVERT.replace(":", "\\:"))
    op.execute(_DOCUMENT.replace(":", "\\:"))
    forward = "true" if direction == "after" else "false"
    op.execute("ALTER TABLE builds DISABLE TRIGGER USER")
    op.execute(f"UPDATE builds SET {column} = pg_temp.version_ranges({column}, {forward})")
    op.execute(f"ALTER TABLE builds ALTER COLUMN {column} SET DEFAULT '{default}'::jsonb")
    op.execute("ALTER TABLE builds ENABLE TRIGGER USER")
    for table, columns in _DOCUMENTS.items():
        op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        for field in columns:
            convert = f'pg_temp.version_document("{field}", {forward})'
            op.execute(f'UPDATE {table} SET "{field}" = {convert} WHERE "{field}" IS DISTINCT FROM {convert}')
        op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
    for path in sorted(_SQL.glob(f"version_spec_{direction}_*.sql")):
        op.execute(path.read_text().replace(":", "\\:"))
    op.execute("SELECT public.refresh_build_compatibility(NULL)")


_CONVERT = """
CREATE OR REPLACE FUNCTION pg_temp.version_ranges(doc jsonb, forward_change boolean)
RETURNS jsonb LANGUAGE plpgsql STRICT AS $$
DECLARE
    result jsonb;
BEGIN
    IF forward_change THEN
        SELECT jsonb_object_agg(lower(e->>'edition'), (
            SELECT jsonb_strip_nulls(jsonb_build_object(
                'include', jsonb_agg(bounds ORDER BY pos) FILTER (WHERE NOT excluded),
                'exclude', jsonb_agg(bounds ORDER BY pos) FILTER (WHERE excluded)
            ))
            FROM (
                SELECT pos, coalesce((c->>'exclude')::boolean, false) AS excluded,
                    jsonb_build_object('from', c->>'first', 'to', CASE
                        WHEN c->>'kind' = 'from' OR ((c->>'onward')::boolean AND NOT coalesce((c->>'exclude')::boolean, false)) THEN NULL
                        ELSE coalesce(c->>'last', c->>'first') END) AS bounds
                FROM jsonb_array_elements(e->'claims') WITH ORDINALITY AS ranges(c, pos)
            ) items
        )) INTO result FROM jsonb_array_elements(doc->'editions') e;
    ELSE
        SELECT jsonb_build_object('editions', jsonb_agg(jsonb_build_object(
            'edition', initcap(name), 'claims', coalesce((
                SELECT jsonb_agg(jsonb_build_object(
                    'kind', CASE WHEN r->>'to' IS NULL THEN 'from' WHEN r->>'to' = r->>'from' THEN 'exact' ELSE 'between' END,
                    'first', r->>'from', 'last', nullif(r->>'to', r->>'from'), 'exclude', group_name = 'exclude', 'onward', false
                ) ORDER BY group_name DESC, pos)
                FROM jsonb_each(spec) groups(group_name, items),
                     jsonb_array_elements(items) WITH ORDINALITY AS ranges(r, pos)
            ), '[]'::jsonb)
        ) ORDER BY name DESC)) INTO result FROM jsonb_each(doc) editions(name, spec);
    END IF;
    RETURN result;
END $$;
"""

_DOCUMENT = """
CREATE OR REPLACE FUNCTION pg_temp.version_document(doc jsonb, forward_change boolean)
RETURNS jsonb LANGUAGE plpgsql STRICT AS $$
DECLARE
    result jsonb;
    old_key text := CASE WHEN forward_change THEN 'compatibility' ELSE 'version_spec' END;
    new_key text := CASE WHEN forward_change THEN 'version_spec' ELSE 'compatibility' END;
    source_key text := CASE WHEN forward_change THEN 'version_spec' ELSE 'unresolved_versions' END;
    target_key text := CASE WHEN forward_change THEN 'unresolved_versions' ELSE 'version_spec' END;
BEGIN
    IF jsonb_typeof(doc) = 'array' THEN
        IF doc->>0 = old_key AND jsonb_array_length(doc) = 3 THEN
            RETURN jsonb_build_array(new_key, pg_temp.version_ranges(nullif(doc->1,'null'),forward_change),
                pg_temp.version_ranges(nullif(doc->2,'null'),forward_change));
        END IF;
        SELECT jsonb_agg(pg_temp.version_document(item, forward_change) ORDER BY pos)
        INTO result FROM jsonb_array_elements(doc) WITH ORDINALITY AS parts(item,pos)
        WHERE NOT (jsonb_typeof(item) = 'array' AND item->>0 = source_key);
        RETURN coalesce(result, '[]');
    ELSIF jsonb_typeof(doc) = 'object' THEN
        SELECT jsonb_object_agg(key, pg_temp.version_document(value, forward_change))
        INTO result FROM jsonb_each(doc);
        IF doc ? old_key THEN
            result := (result - old_key - source_key) || jsonb_build_object(new_key,
                pg_temp.version_ranges(nullif(doc->old_key,'null'),forward_change));
            IF doc ? source_key THEN
                result := result || jsonb_build_object(target_key, doc->source_key);
            END IF;
        END IF;
        IF doc->>'field_id' = old_key THEN
            result := result || jsonb_build_object('field_id',new_key);
        END IF;
        RETURN coalesce(result, '{}');
    END IF;
    RETURN doc;
END $$;
"""
