"""End version ranges that did not reach the newest release when they were declared.

Every working release used to carry on to later ones, so a build declared for 1.16-1.20.4
after 1.21 came out counted as working in 1.21. A claim now carries on only if it is marked
`onward`, which saving a build sets when the claim reaches the newest release at that time.

Existing claims are judged against the releases out when the build was submitted, since the
time of a later edit is not stored with the claims. Releases without a release date never end
a claim, so editions whose dates are missing keep their current behaviour. Record holders can
change; the table triggers queue the affected categories.
"""

from alembic import op
from alembic_utils.pg_function import PGFunction

revision = "8b2f6d0e9a57"
down_revision = "4e9a1c7b2d63"
branch_labels = None
depends_on = None

_NEW = """RETURNS void
    LANGUAGE sql
    AS $$
    WITH bounds AS (
        SELECT b.id AS build_id, e->>'edition' AS edition, lo.release_kind,
               lo.sort_order AS first_order,
               CASE c->>'kind' WHEN 'exact' THEN lo.sort_order WHEN 'between' THEN hi.sort_order END AS last_order,
               coalesce((c->>'exclude')::boolean, false) AS excluded,
               c->>'kind' = 'from' OR coalesce((c->>'onward')::boolean, false) AS onward
        FROM public.builds b
        CROSS JOIN LATERAL jsonb_array_elements(b.release_declaration->'editions') e
        CROSS JOIN LATERAL jsonb_array_elements(e->'claims') c
        JOIN public.versions lo ON lo.edition = e->>'edition' AND lo.label = c->>'first'
        LEFT JOIN public.versions hi ON hi.edition = lo.edition AND hi.label = c->>'last'
        WHERE (target_build_id IS NULL OR b.id = target_build_id)
          AND (c->>'kind' <> 'between' OR hi.release_kind = lo.release_kind)
    ), selections AS (
        SELECT r.build_id, v.id AS version_id, bool_or(r.excluded) AS excluded,
               bool_or(r.onward AND NOT r.excluded) AS onward
        FROM bounds r JOIN public.versions v ON v.edition = r.edition AND v.release_kind = r.release_kind
            AND v.sort_order >= r.first_order AND (r.last_order IS NULL OR v.sort_order <= r.last_order)
        GROUP BY r.build_id, v.id
    ), declared_releases AS (
        SELECT build_id, version_id, onward FROM selections WHERE NOT excluded
        UNION ALL
        SELECT bv.build_id, bv.version_id, true FROM public.build_versions bv
        JOIN public.builds b ON b.id = bv.build_id AND b.release_declaration IS NULL
        WHERE target_build_id IS NULL OR bv.build_id = target_build_id
    ), latest_reports AS (
        SELECT DISTINCT ON (build_id, version_id)
            build_id, version_id, id AS report_id, outcome, reported_at
        FROM public.build_version_reports
        WHERE (target_build_id IS NULL OR build_id = target_build_id) AND NOT server_only AND status = 'confirmed'
          AND EXISTS (
              SELECT 1 FROM public.builds b JOIN public.versions v ON v.id = version_id
              WHERE b.id = build_id AND (b.release_declaration IS NULL OR b.release_declaration @>
                  jsonb_build_object('editions', jsonb_build_array(jsonb_build_object('edition', v.edition))))
          )
        ORDER BY build_id, version_id, id DESC
    ), claims AS (
        -- A working result carries on to later releases if the release was the newest one at the time.
        SELECT r.build_id, r.version_id, r.report_id, r.outcome,
               r.outcome <> 'incompatible' AND (coalesce(d.onward, false) OR NOT EXISTS (
                   SELECT 1 FROM public.versions newer
                   WHERE newer.edition = v.edition AND newer.release_kind = v.release_kind
                     AND newer.sort_order > v.sort_order AND newer.released_at <= r.reported_at
               )) AS onward
        FROM latest_reports r
        JOIN public.versions v ON v.id = r.version_id
        LEFT JOIN declared_releases d ON d.build_id = r.build_id AND d.version_id = r.version_id
        UNION ALL
        SELECT declared.build_id, declared.version_id, NULL, 'declared', declared.onward
        FROM declared_releases declared
        WHERE (target_build_id IS NULL OR declared.build_id = target_build_id)
          AND NOT EXISTS (
              SELECT 1 FROM latest_reports r
              WHERE r.build_id = declared.build_id AND r.version_id = declared.version_id
          )
    ), starts AS (
        SELECT DISTINCT ON (c.build_id, v.edition, v.release_kind) c.build_id, v.edition,
            v.release_kind, v.sort_order
        FROM claims c
        JOIN public.versions v ON v.id = c.version_id
        WHERE c.outcome <> 'incompatible'
        ORDER BY c.build_id, v.edition, v.release_kind, v.sort_order
    ), releases AS (
        SELECT s.build_id, v.id AS version_id, v.edition, v.release_kind, v.sort_order,
               c.report_id, c.outcome, coalesce(c.onward, false) AS onward,
               coalesce(c.outcome = 'incompatible', false) OR v.breaks_compatibility OR
                   CASE WHEN b.release_declaration IS NULL THEN public.minecraft_spec_excludes(b.version_spec, v)
                   ELSE coalesce(x.excluded, false)
                   END AS stops
        FROM starts s
        JOIN public.builds b ON b.id = s.build_id
        JOIN public.versions v ON v.edition = s.edition AND
            v.release_kind = s.release_kind AND v.sort_order >= s.sort_order
        LEFT JOIN claims c ON c.build_id = s.build_id AND c.version_id = v.id
        LEFT JOIN selections x ON x.build_id = s.build_id AND x.version_id = v.id AND x.excluded
    ), segments AS (
        SELECT *,
            count(*) FILTER (WHERE stops) OVER earlier AS stretch,
            count(*) FILTER (WHERE stops OR outcome IS NOT NULL) OVER earlier AS segment
        FROM releases
        WINDOW earlier AS (PARTITION BY build_id, edition, release_kind ORDER BY sort_order)
    ), inherited AS (
        SELECT build_id, version_id, outcome,
            bool_or(onward) OVER (
                PARTITION BY build_id, edition, release_kind, stretch ORDER BY sort_order
            ) AS onward,
            first_value(version_id) OVER basis AS basis_version_id,
            first_value(report_id) OVER basis AS report_id,
            first_value(outcome) OVER basis AS basis_origin
        FROM segments
        WINDOW basis AS (PARTITION BY build_id, edition, release_kind, segment ORDER BY sort_order)
    ), compatibility AS MATERIALIZED (
        SELECT build_id, version_id, basis_version_id, report_id, basis_origin
        FROM inherited
        WHERE basis_origin <> 'incompatible' AND (outcome IS NOT NULL OR onward)
    ), removed AS (
        DELETE FROM public.build_compatible_versions old
        WHERE (target_build_id IS NULL OR old.build_id = target_build_id)
          AND NOT EXISTS (
              SELECT 1 FROM compatibility c
              WHERE c.build_id = old.build_id AND c.version_id = old.version_id
          )
    )
    INSERT INTO public.build_compatible_versions (build_id, version_id, basis_version_id, report_id, origin)
    SELECT build_id, version_id, basis_version_id, report_id,
           CASE WHEN version_id = basis_version_id THEN basis_origin ELSE 'assumed' END
    FROM compatibility
    ORDER BY build_id, version_id
    ON CONFLICT (build_id, version_id) DO UPDATE SET
        basis_version_id = excluded.basis_version_id, report_id = excluded.report_id, origin = excluded.origin
    WHERE (build_compatible_versions.basis_version_id, build_compatible_versions.report_id, build_compatible_versions.origin)
        IS DISTINCT FROM (excluded.basis_version_id, excluded.report_id, excluded.origin);
    $$"""

_OLD = """RETURNS void
    LANGUAGE sql
    AS $$
    WITH bounds AS (
        SELECT b.id AS build_id, e->>'edition' AS edition, lo.release_kind,
               lo.sort_order AS first_order,
               CASE c->>'kind' WHEN 'exact' THEN lo.sort_order WHEN 'between' THEN hi.sort_order END AS last_order,
               coalesce((c->>'exclude')::boolean, false) AS excluded
        FROM public.builds b
        CROSS JOIN LATERAL jsonb_array_elements(b.release_declaration->'editions') e
        CROSS JOIN LATERAL jsonb_array_elements(e->'claims') c
        JOIN public.versions lo ON lo.edition = e->>'edition' AND lo.label = c->>'first'
        LEFT JOIN public.versions hi ON hi.edition = lo.edition AND hi.label = c->>'last'
        WHERE (target_build_id IS NULL OR b.id = target_build_id)
          AND (c->>'kind' <> 'between' OR hi.release_kind = lo.release_kind)
    ), selections AS (
        SELECT r.build_id, v.id AS version_id, bool_or(r.excluded) AS excluded
        FROM bounds r JOIN public.versions v ON v.edition = r.edition AND v.release_kind = r.release_kind
            AND v.sort_order >= r.first_order AND (r.last_order IS NULL OR v.sort_order <= r.last_order)
        GROUP BY r.build_id, v.id
    ), declared_releases AS (
        SELECT build_id, version_id FROM selections WHERE NOT excluded
        UNION ALL
        SELECT bv.build_id, bv.version_id FROM public.build_versions bv
        JOIN public.builds b ON b.id = bv.build_id AND b.release_declaration IS NULL
        WHERE target_build_id IS NULL OR bv.build_id = target_build_id
    ), latest_reports AS (
        SELECT DISTINCT ON (build_id, version_id)
            build_id, version_id, id AS report_id, outcome
        FROM public.build_version_reports
        WHERE (target_build_id IS NULL OR build_id = target_build_id) AND NOT server_only AND status = 'confirmed'
          AND EXISTS (
              SELECT 1 FROM public.builds b JOIN public.versions v ON v.id = version_id
              WHERE b.id = build_id AND (b.release_declaration IS NULL OR b.release_declaration @>
                  jsonb_build_object('editions', jsonb_build_array(jsonb_build_object('edition', v.edition))))
          )
        ORDER BY build_id, version_id, id DESC
    ), claims AS (
        SELECT build_id, version_id, report_id, outcome
        FROM latest_reports
        UNION ALL
        SELECT declared.build_id, declared.version_id, NULL, 'declared'
        FROM declared_releases declared
        WHERE (target_build_id IS NULL OR declared.build_id = target_build_id)
          AND NOT EXISTS (
              SELECT 1 FROM latest_reports r
              WHERE r.build_id = declared.build_id AND r.version_id = declared.version_id
          )
    ), starts AS (
        SELECT DISTINCT ON (c.build_id, v.edition, v.release_kind) c.build_id, v.edition,
            v.release_kind, v.sort_order
        FROM claims c
        JOIN public.versions v ON v.id = c.version_id
        WHERE c.outcome <> 'incompatible'
        ORDER BY c.build_id, v.edition, v.release_kind, v.sort_order
    ), releases AS (
        SELECT s.build_id, v.id AS version_id, v.edition, v.release_kind, v.sort_order,
               c.report_id, c.outcome,
               c.outcome IS NOT NULL OR v.breaks_compatibility OR
                   CASE WHEN b.release_declaration IS NULL THEN public.minecraft_spec_excludes(b.version_spec, v)
                   ELSE coalesce(x.excluded, false)
                   END AS boundary
        FROM starts s
        JOIN public.builds b ON b.id = s.build_id
        JOIN public.versions v ON v.edition = s.edition AND
            v.release_kind = s.release_kind AND v.sort_order >= s.sort_order
        LEFT JOIN claims c ON c.build_id = s.build_id AND c.version_id = v.id
        LEFT JOIN selections x ON x.build_id = s.build_id AND x.version_id = v.id AND x.excluded
    ), segments AS (
        SELECT *, count(*) FILTER (WHERE boundary) OVER (
            PARTITION BY build_id, edition, release_kind ORDER BY sort_order
        ) AS segment
        FROM releases
    ), compatibility AS MATERIALIZED (
        SELECT build_id, version_id,
            first_value(version_id) OVER basis AS basis_version_id,
            first_value(report_id) OVER basis AS report_id,
            first_value(outcome) OVER basis AS basis_origin
        FROM segments
        WINDOW basis AS (PARTITION BY build_id, edition, release_kind, segment ORDER BY sort_order)
    ), removed AS (
        DELETE FROM public.build_compatible_versions old
        WHERE (target_build_id IS NULL OR old.build_id = target_build_id)
          AND NOT EXISTS (
              SELECT 1 FROM compatibility c
              WHERE c.build_id = old.build_id AND c.version_id = old.version_id AND c.basis_origin <> 'incompatible'
          )
    )
    INSERT INTO public.build_compatible_versions (build_id, version_id, basis_version_id, report_id, origin)
    SELECT build_id, version_id, basis_version_id, report_id,
           CASE WHEN version_id = basis_version_id THEN basis_origin ELSE 'assumed' END
    FROM compatibility
    WHERE basis_origin <> 'incompatible'
    ORDER BY build_id, version_id
    ON CONFLICT (build_id, version_id) DO UPDATE SET
        basis_version_id = excluded.basis_version_id, report_id = excluded.report_id, origin = excluded.origin
    WHERE (build_compatible_versions.basis_version_id, build_compatible_versions.report_id, build_compatible_versions.origin)
        IS DISTINCT FROM (excluded.basis_version_id, excluded.report_id, excluded.origin);
    $$"""

_MARK = """
    WITH marked AS (
        SELECT b.id, jsonb_set(b.release_declaration, '{editions}', (
            SELECT jsonb_agg(e || jsonb_build_object('claims', (
                SELECT coalesce(jsonb_agg(
                    CASE WHEN NOT coalesce((c->>'exclude')::boolean, false) AND c->>'kind' <> 'from' AND NOT EXISTS (
                        SELECT 1 FROM public.versions reached JOIN public.versions newer
                            ON newer.edition = reached.edition AND newer.release_kind = reached.release_kind
                            AND newer.sort_order > reached.sort_order
                        WHERE reached.edition = e->>'edition' AND reached.label = coalesce(c->>'last', c->>'first')
                          AND newer.released_at <= b.submission_time
                    ) THEN c || '{"onward": true}' ELSE c END ORDER BY claim_position), '[]')
                FROM jsonb_array_elements(e->'claims') WITH ORDINALITY AS claims(c, claim_position)
            )) ORDER BY edition_position)
            FROM jsonb_array_elements(b.release_declaration->'editions') WITH ORDINALITY AS editions(e, edition_position)
        )) AS declaration
        FROM public.builds b
        WHERE b.release_declaration IS NOT NULL
    )
    UPDATE public.builds b SET release_declaration = marked.declaration
    FROM marked WHERE marked.id = b.id AND marked.declaration IS DISTINCT FROM b.release_declaration
"""


def _replace(definition: str) -> None:
    op.replace_entity(
        PGFunction(
            schema="public", signature="refresh_build_compatibility(target_build_id bigint)", definition=definition
        )
    )
    op.execute("SELECT public.refresh_build_compatibility(NULL)")


def upgrade() -> None:
    # Marking claims must not advance build revisions or make pending edits stale.
    op.execute("ALTER TABLE public.builds DISABLE TRIGGER builds_capture_edit")
    op.execute(_MARK)
    op.execute("ALTER TABLE public.builds ENABLE TRIGGER builds_capture_edit")
    _replace(_NEW)


def downgrade() -> None:
    op.execute("ALTER TABLE public.builds DISABLE TRIGGER builds_capture_edit")
    op.execute("""
        UPDATE public.builds b SET release_declaration = jsonb_set(release_declaration, '{editions}', (
            SELECT jsonb_agg(e || jsonb_build_object('claims', (
                SELECT coalesce(jsonb_agg(c - 'onward' ORDER BY claim_position), '[]')
                FROM jsonb_array_elements(e->'claims') WITH ORDINALITY AS claims(c, claim_position)
            )) ORDER BY edition_position)
            FROM jsonb_array_elements(release_declaration->'editions') WITH ORDINALITY AS editions(e, edition_position)
        )) WHERE release_declaration IS NOT NULL
    """)
    op.execute("ALTER TABLE public.builds ENABLE TRIGGER builds_capture_edit")
    _replace(_OLD)
