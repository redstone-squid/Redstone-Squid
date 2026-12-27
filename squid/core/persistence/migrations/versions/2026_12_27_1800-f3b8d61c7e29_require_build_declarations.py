"""Require every build to declare its editions, and drop the release text that stood in for them.

Stored edits, inferred builds and submissions change to match: a spec no longer lists `versions`,
and an open edit of the old release fields becomes an edit of the declaration.
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import replace

import sqlalchemy as sa
from alembic import op
from alembic_utils.pg_function import PGFunction
from sqlalchemy.dialects.postgresql import JSONB

from squid.core.persistence.migrations.legacy_compatibility import compatibility_from_legacy
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue

revision = "f3b8d61c7e29"
down_revision = "d7a2c4e86b13"
branch_labels = None
depends_on = None

_REFRESH = """RETURNS void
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
    ), latest_reports AS (
        SELECT DISTINCT ON (build_id, version_id)
            build_id, version_id, id AS report_id, outcome, reported_at
        FROM public.build_version_reports
        WHERE (target_build_id IS NULL OR build_id = target_build_id) AND NOT server_only AND status = 'confirmed'
          AND EXISTS (
              SELECT 1 FROM public.builds b JOIN public.versions v ON v.id = version_id
              WHERE b.id = build_id AND b.release_declaration @>
                  jsonb_build_object('editions', jsonb_build_array(jsonb_build_object('edition', v.edition)))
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
               coalesce(c.outcome = 'incompatible', false) OR v.breaks_compatibility
                   OR coalesce(x.excluded, false) AS stops
        FROM starts s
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

_READ_UNDECLARED = (
    (
        """FROM selections WHERE NOT excluded
    ), latest""",
        """FROM selections WHERE NOT excluded
        UNION ALL
        SELECT bv.build_id, bv.version_id, true FROM public.build_versions bv
        JOIN public.builds b ON b.id = bv.build_id AND b.release_declaration IS NULL
        WHERE target_build_id IS NULL OR bv.build_id = target_build_id
    ), latest""",
    ),
    (
        """b.release_declaration @>
                  jsonb_build_object('editions', jsonb_build_array(jsonb_build_object('edition', v.edition)))""",
        """(b.release_declaration IS NULL OR b.release_declaration @>
                  jsonb_build_object('editions', jsonb_build_array(jsonb_build_object('edition', v.edition))))""",
    ),
    (
        """v.breaks_compatibility
                   OR coalesce(x.excluded, false) AS stops""",
        """v.breaks_compatibility OR
                   CASE WHEN b.release_declaration IS NULL THEN public.minecraft_spec_excludes(b.version_spec, v)
                   ELSE coalesce(x.excluded, false)
                   END AS stops""",
    ),
    (
        """FROM starts s
        JOIN public.versions v""",
        """FROM starts s
        JOIN public.builds b ON b.id = s.build_id
        JOIN public.versions v""",
    ),
)
"""How the function also read builds without a declaration."""

# ruff: noqa: RUF001
_EXCLUDES = r"""CREATE FUNCTION public.minecraft_spec_excludes(spec text, v public.versions) RETURNS boolean
    LANGUAGE sql STABLE
    AS $$
    SELECT CASE WHEN v.release_kind = 'beta' THEN EXISTS (
        SELECT FROM regexp_split_to_table(spec, ',') AS part
        CROSS JOIN LATERAL regexp_match(part,
            '^\s*(?:Java\s+)?!\s*(?:Java\s+)?(Beta\s+[0-9._]+)\s*(?:(\+)|[-~–—～]\s*(Beta\s+[0-9._]+))?\s*$', 'i') AS bounds
        JOIN public.versions lo ON lo.edition = v.edition AND lower(lo.label) = lower(bounds[1])
        LEFT JOIN public.versions hi ON hi.edition = v.edition AND lower(hi.label) = lower(bounds[3])
        WHERE v.sort_order >= lo.sort_order AND
            (bounds[2] IS NOT NULL OR v.sort_order <= CASE WHEN bounds[3] IS NULL THEN lo.sort_order ELSE hi.sort_order END)
    ) WHEN spec IS NULL OR v.edition <> CASE
        WHEN strpos(spec, 'Bedrock') > 0 THEN 'Bedrock' ELSE 'Java' END THEN false ELSE EXISTS (
        SELECT 1
        FROM regexp_split_to_table(translate(replace(replace(spec, 'Java', ''), 'Bedrock', ''), (chr(8211) || chr(8212) || '~' || chr(65374)), '----'), ',') AS part
        CROSS JOIN LATERAL regexp_match(
            part, '^\s*!\s*(\d{1,5}\.\d{1,5}(?:\.\d{1,5})?)\s*(?:(\+)|-\s*(\d{1,5}\.\d{1,5}(?:\.\d{1,5})?))?\s*$'
        ) AS matched
        CROSS JOIN LATERAL (
            SELECT string_to_array(matched[1], '.')::integer[] AS low,
                   string_to_array(matched[3], '.')::integer[] AS high,
                   string_to_array(v.label, '.')::integer[] AS release
        ) AS bounds
        WHERE CASE
            WHEN matched[2] IS NOT NULL THEN release >= low
            WHEN high IS NOT NULL THEN release >= low AND release <= CASE
                WHEN cardinality(high) = 2 THEN high || 32767 ELSE high END
            WHEN cardinality(low) = 2 THEN release[1:2] = low
            ELSE release = low
        END
    ) END;
    $$"""

_DEFAULT = """'{"editions": [{"edition": "Java", "claims": []}]}'::jsonb"""

_BUILDS = """
    SELECT b.id, b.release_declaration, b.version_spec,
        ARRAY(SELECT v.edition || ' ' || v.label FROM build_versions bv JOIN versions v ON v.id = bv.version_id
              WHERE bv.build_id = b.id ORDER BY v.edition, v.sort_order) AS versions,
        ARRAY(SELECT DISTINCT v.edition || ' ' || v.label FROM build_compatible_versions cv
              JOIN versions v ON v.id = cv.version_id WHERE cv.build_id = b.id) AS reported
    FROM builds b
"""


def _refresh(definition: str) -> PGFunction:
    return PGFunction(
        schema="public",
        signature="refresh_build_compatibility(target_build_id bigint)",
        definition=definition,
    )


def _declare_builds(releases: list[MinecraftVersion]) -> None:
    connection = op.get_bind()
    rows = connection.execute(sa.text(_BUILDS + " WHERE b.release_declaration IS NULL")).all()
    if rows:
        # A new representation must not advance build revisions or make pending edits stale.
        op.execute("ALTER TABLE public.builds DISABLE TRIGGER builds_capture_edit")
        update = sa.text("UPDATE builds SET release_declaration = :value WHERE id = :id").bindparams(
            sa.bindparam("value", type_=JSONB)
        )
        for row in rows:
            declaration = compatibility_from_legacy(
                row.version_spec, row.versions, releases, reported_versions=row.reported, preserve_declared=True
            )
            # Listed releases always carried on to later ones.
            declaration = declaration.with_onward(row.versions)
            connection.execute(update, {"value": declaration.to_json(), "id": row.id})
        op.execute("SET CONSTRAINTS ALL IMMEDIATE")
        op.execute("SET CONSTRAINTS ALL DEFERRED")
        op.execute("ALTER TABLE public.builds ENABLE TRIGGER builds_capture_edit")
    op.alter_column(
        "builds",
        "release_declaration",
        nullable=False,
        server_default=sa.text(_DEFAULT),
        comment="Builds are for Java unless something says otherwise.",
    )


def _spec(spec: dict, releases: list[MinecraftVersion]) -> dict:
    """Give an inferred spec the claims that saving it used to work out."""
    if "versions" not in spec:
        return spec
    rewritten = dict(spec)
    versions = rewritten.pop("versions")
    text = rewritten.get("version_spec")
    if rewritten.get("compatibility") is None:
        rewritten["compatibility"] = compatibility_from_legacy(text, versions, releases).to_json()
    if versions or text in {"Java", "Bedrock"}:
        # The text was understood. A spec now keeps it only when some of it was not.
        rewritten["version_spec"] = None
    return rewritten


def _edit(build: sa.Row, patch: dict, changes: list, releases: list[MinecraftVersion]) -> tuple[dict, list]:
    """Turn an edit of the old release fields into one of the declaration, as saving it would have."""
    patch = dict(patch)
    old_fields = patch.keys() & {"versions", "version_spec"}
    versions, text = patch.pop("versions", build.versions), patch.pop("version_spec", build.version_spec)
    changes = [change for change in changes if change[0] != "versions"]
    if not old_fields or patch.get("compatibility") is not None:
        return patch, changes
    newest = map(str, ReleaseCatalogue(releases).newest_releases)
    declaration = (
        compatibility_from_legacy(text, versions, releases, reported_versions=build.reported, preserve_declared=True)
        .with_onward(newest)
        .to_json()
    )
    patch["compatibility"] = declaration
    changes = [change for change in changes if change[0] not in {"compatibility", "version_spec"}]
    if declaration != build.release_declaration:
        changes.append(["compatibility", build.release_declaration, declaration])
    if build.version_spec is not None:
        changes.append(["version_spec", build.version_spec, None])
    return patch, sorted(changes, key=lambda change: change[0])


def _rewrite_edits(releases: list[MinecraftVersion]) -> None:
    connection = op.get_bind()
    builds: dict[int, sa.Row] = {}

    def edit(build_id: int, patch: dict, changes: list) -> tuple[dict, list]:
        if build_id not in builds:
            builds[build_id] = connection.execute(sa.text(_BUILDS + " WHERE b.id = :id"), {"id": build_id}).one()
        return _edit(builds[build_id], patch, changes, releases)

    votes = connection.execute(
        sa.text("""
        SELECT t.vote_session_id, t.build_id, t.proposal_patch, t.changes
        FROM build_vote_sessions t JOIN vote_sessions v ON v.id = t.vote_session_id
        WHERE v.status = 'open' AND t.proposal_patch IS NOT NULL
    """)
    ).all()
    update = sa.text(
        "UPDATE build_vote_sessions SET proposal_patch = :patch, changes = :changes WHERE vote_session_id = :id"
    ).bindparams(sa.bindparam("patch", type_=JSONB), sa.bindparam("changes", type_=JSONB))
    for vote in votes:
        patch, changes = edit(vote.build_id, vote.proposal_patch, vote.changes)
        connection.execute(update, {"patch": patch, "changes": changes, "id": vote.vote_session_id})
    submissions = connection.execute(
        sa.text("""
        SELECT s.id, s.build_id, s.content FROM build_submissions s JOIN builds b ON b.id = s.build_id
        WHERE s.edit_vote_id IS NOT NULL AND s.decision IN ('pending', 'changes_requested') AND s.content ? 'patch'
    """)
    ).all()
    update = sa.text("UPDATE build_submissions SET content = :content WHERE id = :id").bindparams(
        sa.bindparam("content", type_=JSONB)
    )
    for row in submissions:
        patch, changes = edit(row.build_id, row.content["patch"], row.content.get("changes", []))
        connection.execute(update, {"content": {**row.content, "patch": patch, "changes": changes}, "id": row.id})


def _rewrite_inference(releases: list[MinecraftVersion]) -> None:
    connection = op.get_bind()
    runs = connection.execute(sa.text("SELECT id, candidates FROM submission_inference_runs")).all()
    update = sa.text("UPDATE submission_inference_runs SET candidates = :value WHERE id = :id").bindparams(
        sa.bindparam("value", type_=JSONB)
    )
    for run in runs:
        candidates = [{**item, "spec": _spec(item["spec"], releases)} for item in run.candidates]
        if candidates != run.candidates:
            connection.execute(update, {"value": candidates, "id": run.id})
    proposals = connection.execute(sa.text("SELECT id, spec, before, after FROM submission_revision_proposals")).all()
    update = sa.text(
        "UPDATE submission_revision_proposals SET spec = :spec, before = :before, after = :after WHERE id = :id"
    ).bindparams(*(sa.bindparam(name, type_=JSONB) for name in ("spec", "before", "after")))
    for row in proposals:
        before, after = ({k: v for k, v in state.items() if k != "versions"} for state in (row.before, row.after))
        connection.execute(update, {"spec": _spec(row.spec, releases), "before": before, "after": after, "id": row.id})


def _digest(payload: Mapping[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _name_source(payload: dict) -> dict:
    spec = dict(payload["spec"])
    versions = spec.pop("versions", [])
    return {**payload, "spec": spec, "source_version": payload.get("source_version") or next(iter(versions), None)}


def _list_source(payload: dict) -> dict:
    payload = dict(payload)
    source = payload.pop("source_version", None)
    return {**payload, "spec": {**payload["spec"], "versions": [source] if source else []}}


def _rewrite_payloads(rewrite: Callable[[dict], dict]) -> None:
    connection = op.get_bind()
    # The migration transaction holds the table lock, so a failure also restores the trigger.
    op.execute("ALTER TABLE submission_finalization_inputs DISABLE TRIGGER submission_finalization_inputs_immutable")
    for name, identity in [("submission_finalization_jobs", "id"), ("submission_finalization_inputs", "job_id")]:
        table = sa.table(
            name, sa.column(identity, sa.Uuid()), sa.column("payload", JSONB()), sa.column("payload_sha256", sa.Text())
        )
        rows = connection.execute(
            sa.select(table.c[identity], table.c.payload).where(table.c.payload.is_not(None))
        ).all()
        for row_id, payload in rows:
            rewritten = rewrite(payload)
            connection.execute(
                table.update()
                .where(table.c[identity] == row_id)
                .values(payload=rewritten, payload_sha256=_digest(rewritten))
            )
    op.execute("ALTER TABLE submission_finalization_inputs ENABLE TRIGGER submission_finalization_inputs_immutable")


def upgrade() -> None:
    releases = [
        replace(MinecraftVersion.parse(label, edition), position=position)
        for label, edition, position in op.get_bind().execute(
            sa.text("SELECT label, edition, sort_order FROM versions")
        )
    ]
    _declare_builds(releases)
    op.replace_entity(_refresh(_REFRESH))
    op.drop_entity(PGFunction.from_sql(_EXCLUDES))
    _rewrite_edits(releases)
    _rewrite_inference(releases)
    _rewrite_payloads(_name_source)


def downgrade() -> None:
    """Restore the columns and functions. Rewritten edits and inferred specs still read as they are."""
    _rewrite_payloads(_list_source)
    op.create_entity(PGFunction.from_sql(_EXCLUDES))
    definition = _REFRESH
    for current, previous in _READ_UNDECLARED:
        definition = definition.replace(current, previous)
    op.replace_entity(_refresh(definition))
    op.alter_column("builds", "release_declaration", nullable=True, server_default=None, comment=None)
