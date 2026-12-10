"""Store per-edition release claims and project them against catalogue order."""

from dataclasses import replace

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.versions.domain import MinecraftVersion

revision = "a1b7c901ed34"
down_revision = "b97ca14e26f3"
branch_labels = None
depends_on = None

_REWRITES = (
    (
        "build_history_snapshot_v1(bigint)",
        """'version_spec', b.version_spec""",
        """'release_declaration', b.release_declaration, 'version_spec', b.version_spec""",
    ),
    (
        "record_submission_decision()",
        """'version_spec', b.version_spec""",
        """'compatibility', b.release_declaration, 'version_spec', b.version_spec""",
    ),
    (
        "backfill_build_compatibility(text)",
        """WHERE (
            lower""",
        """WHERE b.release_declaration IS NULL AND (
            lower""",
    ),
    (
        "refresh_build_compatibility(bigint)",
        """WITH latest_reports AS (""",
        """WITH bounds AS (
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
    ), latest_reports AS (""",
    ),
    (
        "refresh_build_compatibility(bigint)",
        """AND NOT server_only AND status = 'confirmed'""",
        """AND NOT server_only AND status = 'confirmed'
          AND EXISTS (
              SELECT 1 FROM public.builds b JOIN public.versions v ON v.id = version_id
              WHERE b.id = build_id AND (b.release_declaration IS NULL OR b.release_declaration @>
                  jsonb_build_object('editions', jsonb_build_array(jsonb_build_object('edition', v.edition))))
          )""",
    ),
    (
        "refresh_build_compatibility(bigint)",
        """FROM public.build_versions declared""",
        """FROM declared_releases declared""",
    ),
    (
        "refresh_build_compatibility(bigint)",
        """public.minecraft_spec_excludes(b.version_spec, v) AS boundary""",
        """CASE WHEN b.release_declaration IS NULL THEN public.minecraft_spec_excludes(b.version_spec, v)
                   ELSE EXISTS (SELECT 1 FROM selections x WHERE x.build_id = s.build_id AND x.version_id = v.id AND x.excluded)
                   END AS boundary""",
    ),
)


def _functions(*, upgrading: bool) -> None:
    for signature, old, new in _REWRITES if upgrading else reversed(_REWRITES):
        definition = op.get_bind().scalar(
            sa.text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"), {"signature": signature}
        )
        before, after = (old, new) if upgrading else (new, old)
        assert before in definition
        op.execute(sa.schema.DDL(definition.replace(before, after)))


def upgrade() -> None:
    with op.get_context().autocommit_block():
        pass
    conn = op.get_bind()
    op.add_column("builds", sa.Column("release_declaration", JSONB(), nullable=True))
    _functions(upgrading=True)
    # Rewriting the representation must not advance every build revision or stale
    # pending edit proposals. The ordinary search and record refresh triggers still run.
    op.execute("ALTER TABLE public.builds DISABLE TRIGGER builds_capture_edit")
    op.execute("""
        CREATE TEMPORARY TABLE previous_build_releases ON COMMIT DROP AS
        SELECT build_id, version_id, basis_version_id, report_id, origin FROM build_compatible_versions
    """)
    releases = [
        replace(MinecraftVersion.parse(label, edition), position=position)
        for label, edition, position in conn.execute(
            sa.text("SELECT label, edition, sort_order FROM versions ORDER BY edition, sort_order")
        )
    ]
    catalogue = {str(v): v for v in releases}
    rows = conn.execute(
        sa.text("""
        SELECT b.id, CASE WHEN NOT EXISTS (SELECT 1 FROM build_versions WHERE build_id=b.id)
                AND EXISTS (SELECT 1 FROM build_version_reports r JOIN versions v ON v.id=r.version_id
                            WHERE r.build_id=b.id AND r.server_only AND r.status='confirmed'
                              AND b.version_spec=v.edition || ' ' || v.label)
                THEN split_part(b.version_spec,' ',1) ELSE b.version_spec END,
            ARRAY(SELECT v.edition || ' ' || v.label FROM build_versions bv JOIN versions v ON v.id=bv.version_id
                  WHERE bv.build_id=b.id ORDER BY v.edition,v.sort_order),
            ARRAY(SELECT DISTINCT v.edition || ' ' || v.label FROM build_compatible_versions cv
                  JOIN versions v ON v.id=cv.version_id WHERE cv.build_id=b.id),
            CASE WHEN b.version_spec LIKE '%!%' THEN ARRAY(
                SELECT v.edition || ' ' || v.label FROM versions v WHERE public.minecraft_spec_excludes(b.version_spec, v)
            ) ELSE ARRAY[]::text[] END
        FROM builds b WHERE b.release_declaration IS NULL
    """)
    )
    update = sa.text(
        "UPDATE builds SET release_declaration=:value WHERE id=:id AND release_declaration IS NULL"
    ).bindparams(sa.bindparam("value", type_=JSONB))
    for build_id, spec, versions, reported, exclusions in rows:
        declaration = BuildCompatibility.from_legacy(
            spec, versions, releases, reported_versions=reported, preserve_declared=True
        )
        # All-time records used the projected editions, with a Java fallback whenever
        # neither the text nor a projected release identified Bedrock.
        old_editions = {name.split(" ", 1)[0] for name in reported}
        old_editions.update(edition for edition in ("Java", "Bedrock") if edition.lower() in (spec or "").lower())
        if not old_editions:
            old_editions.add("Java")
        if not old_editions.issubset(entry.edition for entry in declaration.editions):
            missing = tuple(
                EditionClaims(edition)
                for edition in ("Java", "Bedrock")
                if edition in old_editions and not any(entry.edition == edition for entry in declaration.editions)
            )
            declaration = BuildCompatibility((*declaration.editions, *missing))
        # SQL used numeric exclusion bounds even when an endpoint was never catalogued.
        # Recover those boundaries from the old predicate before changing the projection.
        if spec and "!" in spec:
            entries = []
            for entry in declaration.editions:
                expected = {name for name in exclusions if catalogue[name].edition == entry.edition} - set(versions)
                actual = {
                    name for claim in entry.claims if claim.exclude for name in claim.select(entry.edition, catalogue)
                }
                if actual != expected:
                    claims = tuple(c for c in entry.claims if not c.exclude)
                    claims += tuple(
                        ReleaseClaim("exact", catalogue[name].number, exclude=True) for name in sorted(expected)
                    )
                    entry = EditionClaims(entry.edition, claims)
                entries.append(entry)
            declaration = BuildCompatibility(tuple(entries))
        conn.execute(update, {"value": declaration.to_json(), "id": build_id})
    op.execute("SELECT public.refresh_build_compatibility(NULL)")
    op.execute("ALTER TABLE public.builds ENABLE TRIGGER builds_capture_edit")
    difference = conn.execute(
        sa.text("""
        SELECT coalesce(before.build_id, after.build_id), coalesce(before.version_id, after.version_id)
        FROM previous_build_releases before FULL JOIN build_compatible_versions after USING (build_id, version_id)
        WHERE (before.basis_version_id, before.report_id, before.origin)
              IS DISTINCT FROM (after.basis_version_id, after.report_id, after.origin)
        LIMIT 1
    """)
    ).first()
    if difference is not None:
        msg = f"Compatibility backfill changed release evidence for build {difference[0]}, release {difference[1]}."
        raise RuntimeError(msg)


def downgrade() -> None:
    _functions(upgrading=False)
    op.drop_column("builds", "release_declaration")
    op.execute("SELECT public.refresh_build_compatibility(NULL)")
