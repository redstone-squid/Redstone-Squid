"""Index record titles at all-time and at each alias target.

Search documents were keyed by per-version record. Each timeline title now has a
document at all-time, `record:<title ID>`, and one at each release an alias of its
edition targets, `record:<title ID>@<version ID>`. Triggers on the timeline and on
the aliases queue those keys; the triggers on the per-version tables go.
"""

from alembic_utils.pg_function import PGFunction
from alembic_utils.pg_trigger import PGTrigger

from alembic import op

revision = "9c3e5a1f7b24"
down_revision = "5b7e3a90c4d1"
branch_labels = None
depends_on = None

_FUNCTIONS = (
    "CREATE FUNCTION public.enqueue_title_search(title_ids bigint[]) RETURNS void\n    LANGUAGE sql\n    AS $$\n    SELECT public.upsert_search_projection_requests(\n        'record',\n        ARRAY(\n            SELECT 'record:' || t.id::text\n            FROM public.record_timeline_titles t\n            WHERE t.id = ANY(title_ids)\n            UNION\n            SELECT 'record:' || t.id::text || '@' || a.version_id::text\n            FROM public.record_timeline_titles t\n            JOIN public.record_version_aliases a ON a.edition = t.edition AND a.version_id IS NOT NULL\n            WHERE t.id = ANY(title_ids)\n        ),\n        'upsert'\n    );\n$$;",
    "CREATE FUNCTION public.enqueue_timeline_search() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nBEGIN\n    IF TG_OP = 'INSERT' THEN\n        PERFORM public.enqueue_title_search(ARRAY(SELECT DISTINCT title_id FROM new_rows));\n    ELSIF TG_OP = 'DELETE' THEN\n        PERFORM public.enqueue_title_search(ARRAY(SELECT DISTINCT title_id FROM old_rows));\n    ELSE\n        PERFORM public.enqueue_title_search(ARRAY(SELECT title_id FROM new_rows UNION SELECT title_id FROM old_rows));\n    END IF;\n    RETURN NULL;\nEND;\n$$;",
    "CREATE FUNCTION public.enqueue_alias_search() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    editions text[];\n    versions smallint[];\nBEGIN\n    IF TG_OP = 'INSERT' THEN\n        SELECT array_agg(edition), array_agg(version_id) INTO editions, versions FROM new_rows;\n    ELSIF TG_OP = 'DELETE' THEN\n        SELECT array_agg(edition), array_agg(version_id) INTO editions, versions FROM old_rows;\n    ELSE\n        SELECT array_agg(moved.edition), array_agg(moved.version_id) INTO editions, versions\n        FROM new_rows n\n        JOIN old_rows o ON (o.edition, o.name) = (n.edition, n.name)\n        CROSS JOIN LATERAL (VALUES (n.edition, n.version_id), (o.edition, o.version_id)) AS moved(edition, version_id)\n        WHERE n.version_id IS DISTINCT FROM o.version_id;\n    END IF;\n    IF editions IS NULL THEN\n        RETURN NULL;\n    END IF;\n    PERFORM public.upsert_search_projection_requests(\n        'record',\n        ARRAY(\n            SELECT 'record:' || t.id::text || '@' || target.version_id::text\n            FROM unnest(editions, versions) AS target(edition, version_id)\n            JOIN public.record_timeline_titles t ON t.edition = target.edition\n            WHERE target.version_id IS NOT NULL\n        ),\n        'upsert'\n    );\n    RETURN NULL;\nEND;\n$$;",
)

_TRIGGERS = (
    "CREATE TRIGGER record_timeline_current_enqueue_search_delete\n    AFTER DELETE ON public.record_timeline_current\n    REFERENCING OLD TABLE AS old_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_timeline_search();",
    "CREATE TRIGGER record_timeline_current_enqueue_search_insert\n    AFTER INSERT ON public.record_timeline_current\n    REFERENCING NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_timeline_search();",
    "CREATE TRIGGER record_timeline_current_enqueue_search_update\n    AFTER UPDATE ON public.record_timeline_current\n    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_timeline_search();",
    "CREATE TRIGGER record_version_aliases_enqueue_search_delete\n    AFTER DELETE ON public.record_version_aliases\n    REFERENCING OLD TABLE AS old_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_alias_search();",
    "CREATE TRIGGER record_version_aliases_enqueue_search_insert\n    AFTER INSERT ON public.record_version_aliases\n    REFERENCING NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_alias_search();",
    "CREATE TRIGGER record_version_aliases_enqueue_search_update\n    AFTER UPDATE ON public.record_version_aliases\n    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_alias_search();",
)

_DEPENDENT = "CREATE FUNCTION public.enqueue_dependent_record_search() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    kinds text[];\n    keys text[];\nBEGIN\n    IF TG_OP = 'INSERT' THEN\n        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM new_rows;\n    ELSIF TG_OP = 'DELETE' THEN\n        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM old_rows;\n    ELSE\n        SELECT array_agg(n.resource_kind), array_agg(n.source_key) INTO kinds, keys\n        FROM new_rows n JOIN old_rows o ON o.id = n.id\n        WHERE (n.title, n.status, n.document_data) IS DISTINCT FROM (o.title, o.status, o.document_data);\n    END IF;\n    IF kinds IS NULL THEN\n        RETURN NULL;\n    END IF;\n    -- CASE keeps the casts away from keys of other kinds.\n    PERFORM public.enqueue_title_search(\n        ARRAY(\n            SELECT DISTINCT c.title_id\n            FROM unnest(kinds, keys) AS changed(kind, key)\n            JOIN public.record_timeline_outcome_builds b\n                ON b.build_id = CASE WHEN changed.kind = 'build' AND changed.key ~ '^[0-9]+$' THEN changed.key::bigint END\n                AND NOT b.tied\n            JOIN public.record_timeline_current c ON c.outcome_id = b.outcome_id\n        )\n    );\n    PERFORM public.upsert_search_projection_requests(\n        'record',\n        ARRAY(\n            SELECT d.source_key\n            FROM unnest(kinds, keys) AS changed(kind, key)\n            JOIN public.search_values v\n                ON v.field_name = 'category_tag_id'\n                AND v.numeric_value = CASE\n                    WHEN changed.kind = 'metadata' AND changed.key ~ '^tag:[0-9]+$'\n                    THEN split_part(changed.key, ':', 2)::numeric\n                END\n            JOIN public.search_documents d ON d.id = v.document_id AND d.resource_kind = 'record'\n        ),\n        'upsert'\n    );\n    RETURN NULL;\nEND;\n$$;"

_OLD_DEPENDENT = "CREATE FUNCTION public.enqueue_dependent_record_search() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    kinds text[];\n    keys text[];\nBEGIN\n    IF TG_OP = 'INSERT' THEN\n        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM new_rows;\n    ELSIF TG_OP = 'DELETE' THEN\n        SELECT array_agg(resource_kind), array_agg(source_key) INTO kinds, keys FROM old_rows;\n    ELSE\n        SELECT array_agg(n.resource_kind), array_agg(n.source_key) INTO kinds, keys\n        FROM new_rows n JOIN old_rows o ON o.id = n.id\n        WHERE (n.title, n.status, n.document_data) IS DISTINCT FROM (o.title, o.status, o.document_data);\n    END IF;\n    IF kinds IS NULL THEN\n        RETURN NULL;\n    END IF;\n    -- CASE keeps the casts away from keys of other kinds.\n    PERFORM public.upsert_search_projection_requests(\n        'record',\n        ARRAY(\n            SELECT 'record:' || r.title_id::text\n            FROM unnest(kinds, keys) AS changed(kind, key)\n            JOIN public.title_holders h\n                ON h.build_id = CASE WHEN changed.kind = 'build' AND changed.key ~ '^[0-9]+$' THEN changed.key::bigint END\n            JOIN public.title_results r ON r.id = h.result_id\n            UNION\n            SELECT d.source_key\n            FROM unnest(kinds, keys) AS changed(kind, key)\n            JOIN public.search_values v\n                ON v.field_name = 'category_tag_id'\n                AND v.numeric_value = CASE\n                    WHEN changed.kind = 'metadata' AND changed.key ~ '^tag:[0-9]+$'\n                    THEN split_part(changed.key, ':', 2)::numeric\n                END\n            JOIN public.search_documents d ON d.id = v.document_id AND d.resource_kind = 'record'\n        ),\n        'upsert'\n    );\n    RETURN NULL;\nEND;\n$$;"

_OLD_FUNCTION = "CREATE FUNCTION public.enqueue_record_search_projection() RETURNS trigger\n    LANGUAGE plpgsql\n    AS $$\nDECLARE\n    record_ids bigint[];\nBEGIN\n    IF TG_TABLE_NAME IN ('title_results', 'title_holder_history') THEN\n        IF TG_OP = 'INSERT' THEN\n            record_ids := ARRAY(SELECT title_id FROM new_rows);\n        ELSIF TG_OP = 'DELETE' THEN\n            record_ids := ARRAY(SELECT title_id FROM old_rows);\n        ELSE\n            record_ids := ARRAY(SELECT title_id FROM new_rows UNION SELECT title_id FROM old_rows);\n        END IF;\n    ELSIF TG_TABLE_NAME IN ('title_holders', 'title_tied_builds') THEN\n        -- Rows deleted with their result find no result here; the result's own trigger queues the record.\n        IF TG_OP = 'INSERT' THEN\n            record_ids := ARRAY(\n                SELECT r.title_id FROM new_rows c JOIN public.title_results r ON r.id = c.result_id\n            );\n        ELSIF TG_OP = 'DELETE' THEN\n            record_ids := ARRAY(\n                SELECT r.title_id FROM old_rows c JOIN public.title_results r ON r.id = c.result_id\n            );\n        ELSE\n            record_ids := ARRAY(\n                SELECT r.title_id\n                FROM (SELECT result_id FROM new_rows UNION SELECT result_id FROM old_rows) c\n                JOIN public.title_results r ON r.id = c.result_id\n            );\n        END IF;\n    ELSIF TG_OP = 'DELETE' THEN\n        record_ids := ARRAY(SELECT id FROM old_rows);\n    ELSE\n        -- Records are updated by every recompute; only retirement and revival change their documents.\n        record_ids := ARRAY(\n            SELECT n.id\n            FROM new_rows n JOIN old_rows o ON o.id = n.id\n            WHERE n.retired_at IS DISTINCT FROM o.retired_at\n        );\n    END IF;\n    PERFORM public.upsert_search_projection_requests(\n        'record', ARRAY(SELECT 'record:' || id::text FROM unnest(record_ids) AS ids(id)), 'upsert'\n    );\n    RETURN NULL;\nEND;\n$$;"

_OLD_TRIGGERS = (
    "CREATE TRIGGER record_titles_enqueue_search_delete\n    AFTER DELETE ON public.record_titles\n    REFERENCING OLD TABLE AS old_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER record_titles_enqueue_search_update\n    AFTER UPDATE ON public.record_titles\n    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_holder_history_enqueue_search_delete\n    AFTER DELETE ON public.title_holder_history\n    REFERENCING OLD TABLE AS old_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_holder_history_enqueue_search_insert\n    AFTER INSERT ON public.title_holder_history\n    REFERENCING NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_holder_history_enqueue_search_update\n    AFTER UPDATE ON public.title_holder_history\n    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_holders_enqueue_search_delete\n    AFTER DELETE ON public.title_holders\n    REFERENCING OLD TABLE AS old_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_holders_enqueue_search_insert\n    AFTER INSERT ON public.title_holders\n    REFERENCING NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_holders_enqueue_search_update\n    AFTER UPDATE ON public.title_holders\n    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_results_enqueue_search_delete\n    AFTER DELETE ON public.title_results\n    REFERENCING OLD TABLE AS old_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_results_enqueue_search_insert\n    AFTER INSERT ON public.title_results\n    REFERENCING NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_results_enqueue_search_update\n    AFTER UPDATE ON public.title_results\n    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_tied_builds_enqueue_search_delete\n    AFTER DELETE ON public.title_tied_builds\n    REFERENCING OLD TABLE AS old_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_tied_builds_enqueue_search_insert\n    AFTER INSERT ON public.title_tied_builds\n    REFERENCING NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
    "CREATE TRIGGER title_tied_builds_enqueue_search_update\n    AFTER UPDATE ON public.title_tied_builds\n    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows\n    FOR EACH STATEMENT\n    EXECUTE FUNCTION public.enqueue_record_search_projection();",
)


def upgrade() -> None:
    for trigger in _OLD_TRIGGERS:
        op.drop_entity(PGTrigger.from_sql(trigger))
    op.drop_entity(PGFunction.from_sql(_OLD_FUNCTION))
    for function in _FUNCTIONS:
        op.create_entity(PGFunction.from_sql(function))
    op.replace_entity(PGFunction.from_sql(_DEPENDENT))
    for trigger in _TRIGGERS:
        op.create_entity(PGTrigger.from_sql(trigger))
    # Reload every record document: the loader deletes those of per-version records
    # and writes each title's new ones.
    op.execute(
        "SELECT public.upsert_search_projection_requests("
        "'record', ARRAY(SELECT source_key FROM search_documents WHERE resource_kind = 'record'), 'upsert')"
    )
    op.execute("SELECT public.enqueue_title_search(ARRAY(SELECT id FROM record_timeline_titles))")


def downgrade() -> None:
    for trigger in _TRIGGERS:
        op.drop_entity(PGTrigger.from_sql(trigger))
    op.replace_entity(PGFunction.from_sql(_OLD_DEPENDENT))
    for function in reversed(_FUNCTIONS):
        op.drop_entity(PGFunction.from_sql(function))
    op.create_entity(PGFunction.from_sql(_OLD_FUNCTION))
    for trigger in _OLD_TRIGGERS:
        op.create_entity(PGTrigger.from_sql(trigger))
