"""Store the conventional inline wording alongside each formal record heading."""

from alembic import op

revision = "49ea36b7c112"
down_revision = "a71f420e8c6b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The preceding migration omitted the comment declared by the tag model.
    op.execute(
        "COMMENT ON COLUMN tag_definitions.opposite_names IS "
        "'Names for the absence of this tag, with the preferred title wording first.'"
    )
    op.execute("ALTER TABLE title_definitions ADD COLUMN inline_name text")
    # Formal subtitles start with the component terms. Match whole classified names
    # (including multi-word names) and keep the remaining historical wording intact.
    op.execute("""
        WITH RECURSIVE names AS (
            SELECT d.id, d.title, initcap(replace(r.base_title, '_', ' ')) AS criterion,
                   coalesce(d.subtitle, '') AS remaining, ''::text AS components
            FROM title_definitions d JOIN record_titles r ON r.public_id = d.title_id
            UNION ALL
            SELECT n.id, n.title, n.criterion, ltrim(substr(n.remaining, length(tag.name) + 1)),
                   concat_ws(' ', nullif(n.components, ''), left(n.remaining, length(tag.name)))
            FROM names n
            CROSS JOIN LATERAL (
                SELECT t.display_name AS name FROM title_definition_tags dt
                JOIN tag_definitions t ON t.id = dt.tag_id
                WHERE dt.definition_id = n.id AND t.restriction_type = 'component'
                  AND btrim(t.display_name) <> ''
                  AND starts_with(lower(n.remaining) || ' ', lower(t.display_name) || ' ')
                ORDER BY length(t.display_name) DESC, t.id LIMIT 1
            ) tag
        ), rendered AS (
            SELECT DISTINCT ON (id) id, concat_ws(' ',
                CASE WHEN components = '' THEN title
                     WHEN starts_with(title, criterion || ' ') THEN
                         criterion || ' ' || components || substr(title, length(criterion) + 1)
                     ELSE components || ' ' || title END,
                CASE WHEN remaining <> '' THEN '(' || remaining || ')' END
            ) AS inline_name
            FROM names ORDER BY id, length(remaining)
        )
        UPDATE title_definitions d SET inline_name = rendered.inline_name FROM rendered WHERE d.id = rendered.id
    """)
    op.execute("ALTER TABLE title_definitions ALTER COLUMN inline_name SET NOT NULL")
    op.execute("""
        UPDATE search_documents s SET document_data = jsonb_set(s.document_data, '{inline_name}', to_jsonb(d.inline_name))
        FROM title_definitions d
        WHERE s.resource_kind = 'record' AND s.document_data->>'definition_id' = d.id::text
    """)
    op.execute("""
        SELECT upsert_search_projection_request(resource_kind, source_key, 'upsert')
        FROM search_documents WHERE resource_kind IN ('build', 'record')
    """)


def downgrade() -> None:
    op.execute("COMMENT ON COLUMN tag_definitions.opposite_names IS NULL")
    op.drop_column("title_definitions", "inline_name")
