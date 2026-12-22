"""Infer a release for builds that name only an edition.

Since builds store release claims per edition, a submission without a version kept the
edition alone, and the backfill skipped it because it only considered builds without a
declaration. Such a build counts as built in the release current at its submission, like
older ones. Bedrock release dates still need checking before an operator runs it for Bedrock.
"""

from alembic import op
from alembic_utils.pg_function import PGFunction

revision = "4e9a1c7b2d63"
down_revision = "7d2e4a9c1f58"
branch_labels = None
depends_on = None

_HEAD = """RETURNS bigint
    LANGUAGE plpgsql
    AS $$
DECLARE
    inserted bigint;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('build compatibility', 0));

    WITH releases AS (
        SELECT id, released_at, lead(released_at) OVER release_order AS next_release,
               lead(id) OVER release_order AS next_id
        FROM public.versions
        WHERE edition = target_edition AND release_kind = 'release'
        WINDOW release_order AS (ORDER BY sort_order)
    ), candidates AS (
        SELECT b.id, b.submission_time
        FROM public.builds b
"""

_TAIL = """          AND (
              EXISTS (SELECT 1 FROM public.build_source_messages WHERE build_id = b.id AND position = 0)
              OR EXISTS (SELECT 1 FROM public.build_submissions WHERE build_id = b.id AND finalization_job_id IS NOT NULL)
          )
    )
    INSERT INTO public.build_version_reports (build_id, version_id, outcome, reported_at)
    SELECT c.id, r.id, 'submission_date', c.submission_time
    FROM candidates c
    JOIN LATERAL (
        SELECT id FROM releases
        WHERE released_at <= c.submission_time
          AND (next_id IS NULL OR c.submission_time < next_release)
        ORDER BY released_at DESC LIMIT 1
    ) r ON true;

    GET DIAGNOSTICS inserted = ROW_COUNT;
    IF inserted > 0 THEN
        PERFORM public.refresh_build_compatibility(NULL);
    END IF;
    RETURN inserted;
END;
    $$"""

_DECLARED_EDITION = """        WHERE EXISTS (
            SELECT 1 FROM jsonb_array_elements(b.release_declaration -> 'editions') e
            WHERE e ->> 'edition' = target_edition AND coalesce(e -> 'claims', '[]') = '[]'
        )
          -- Other text is a release the catalogue lacks, so the submission date says nothing.
          AND coalesce(lower(btrim(b.version_spec)), '') IN ('', lower(target_edition))
          AND NOT EXISTS (
              SELECT 1 FROM public.build_version_reports r JOIN public.versions v ON v.id = r.version_id
              WHERE r.build_id = b.id AND r.status = 'confirmed' AND v.edition = target_edition
          )
"""

_NO_DECLARATION = """        WHERE b.release_declaration IS NULL AND (
            lower(btrim(b.version_spec)) = lower(target_edition)
            OR (
                nullif(btrim(b.version_spec), '') IS NULL AND target_edition = 'Java'
                AND b.extra_info -> 'source_submission' ->> 'origin' IN ('discord', 'paper', 'fabric')
            )
        )
          AND NOT EXISTS (SELECT 1 FROM public.build_versions WHERE build_id = b.id)
          AND NOT EXISTS (SELECT 1 FROM public.build_version_reports WHERE build_id = b.id AND status = 'confirmed')
"""


def _function(condition: str) -> PGFunction:
    return PGFunction(
        schema="public",
        signature="backfill_build_compatibility(target_edition text)",
        definition=_HEAD + condition + _TAIL,
    )


def upgrade() -> None:
    op.replace_entity(_function(_DECLARED_EDITION))
    op.execute("SELECT public.backfill_build_compatibility('Java')")


def downgrade() -> None:
    # The inferred releases stay: they are ordinary compatibility reports.
    op.replace_entity(_function(_NO_DECLARATION))
