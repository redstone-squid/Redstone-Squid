"""Backfill Java release dates and infer compatibility for dated, edition-qualified builds."""

from alembic import op

revision = "7e51bc4f2d63"
down_revision = "e487d650b142"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Mojang's stable Java releases from the modern launcher onward.
    # https://piston-meta.mojang.com/mc/game/version_manifest_v2.json
    op.execute("ALTER TABLE versions DISABLE TRIGGER versions_capture_edit")
    op.execute("""
        UPDATE versions v SET released_at = timestamps.released_at
        FROM (VALUES
            (1, 6, 1, '2013-06-28T14:48:41+00:00'::timestamptz),
            (1, 6, 2, '2013-07-05T13:09:02+00:00'::timestamptz),
            (1, 6, 4, '2013-09-19T15:52:37+00:00'::timestamptz),
            (1, 7, 2, '2013-10-25T13:00:00+00:00'::timestamptz),
            (1, 7, 3, '2013-12-06T13:55:34+00:00'::timestamptz),
            (1, 7, 4, '2013-12-09T12:28:10+00:00'::timestamptz),
            (1, 7, 5, '2014-02-26T09:22:17+00:00'::timestamptz),
            (1, 7, 6, '2014-04-09T07:52:06+00:00'::timestamptz),
            (1, 7, 7, '2014-04-09T07:52:16+00:00'::timestamptz),
            (1, 7, 8, '2014-04-09T07:58:16+00:00'::timestamptz),
            (1, 7, 9, '2014-04-14T13:29:23+00:00'::timestamptz),
            (1, 7, 10, '2014-05-14T17:29:23+00:00'::timestamptz),
            (1, 8, 0, '2014-09-02T08:24:35+00:00'::timestamptz),
            (1, 8, 1, '2014-11-24T14:13:31+00:00'::timestamptz),
            (1, 8, 2, '2015-02-19T15:47:29+00:00'::timestamptz),
            (1, 8, 3, '2015-02-20T14:00:09+00:00'::timestamptz),
            (1, 8, 4, '2015-04-17T11:37:50+00:00'::timestamptz),
            (1, 8, 5, '2015-05-22T11:15:28+00:00'::timestamptz),
            (1, 8, 6, '2015-05-25T10:31:19+00:00'::timestamptz),
            (1, 8, 7, '2015-06-05T10:10:44+00:00'::timestamptz),
            (1, 8, 8, '2015-07-27T10:31:28+00:00'::timestamptz),
            (1, 8, 9, '2015-12-03T09:24:39+00:00'::timestamptz),
            (1, 9, 0, '2016-02-29T13:49:54+00:00'::timestamptz),
            (1, 9, 1, '2016-03-30T13:43:07+00:00'::timestamptz),
            (1, 9, 2, '2016-03-30T15:23:55+00:00'::timestamptz),
            (1, 9, 3, '2016-05-10T08:33:35+00:00'::timestamptz),
            (1, 9, 4, '2016-05-10T10:17:16+00:00'::timestamptz),
            (1, 10, 0, '2016-06-08T13:06:18+00:00'::timestamptz),
            (1, 10, 1, '2016-06-22T10:13:22+00:00'::timestamptz),
            (1, 10, 2, '2016-06-23T09:17:32+00:00'::timestamptz),
            (1, 11, 0, '2016-11-14T14:34:40+00:00'::timestamptz),
            (1, 11, 1, '2016-12-20T14:05:34+00:00'::timestamptz),
            (1, 11, 2, '2016-12-21T09:29:12+00:00'::timestamptz),
            (1, 12, 0, '2017-06-02T13:50:27+00:00'::timestamptz),
            (1, 12, 1, '2017-08-03T12:40:39+00:00'::timestamptz),
            (1, 12, 2, '2017-09-18T08:39:46+00:00'::timestamptz),
            (1, 13, 0, '2018-07-18T15:11:46+00:00'::timestamptz),
            (1, 13, 1, '2018-08-22T14:03:42+00:00'::timestamptz),
            (1, 13, 2, '2018-10-22T11:41:07+00:00'::timestamptz),
            (1, 14, 0, '2019-04-23T14:52:44+00:00'::timestamptz),
            (1, 14, 1, '2019-05-13T11:10:12+00:00'::timestamptz),
            (1, 14, 2, '2019-05-27T11:48:25+00:00'::timestamptz),
            (1, 14, 3, '2019-06-24T12:52:52+00:00'::timestamptz),
            (1, 14, 4, '2019-07-19T09:25:47+00:00'::timestamptz),
            (1, 15, 0, '2019-12-09T13:13:38+00:00'::timestamptz),
            (1, 15, 1, '2019-12-16T10:29:47+00:00'::timestamptz),
            (1, 15, 2, '2020-01-17T10:03:52+00:00'::timestamptz),
            (1, 16, 0, '2020-06-23T16:20:52+00:00'::timestamptz),
            (1, 16, 1, '2020-06-24T10:31:40+00:00'::timestamptz),
            (1, 16, 2, '2020-08-11T10:13:46+00:00'::timestamptz),
            (1, 16, 3, '2020-09-10T13:42:37+00:00'::timestamptz),
            (1, 16, 4, '2020-10-29T15:49:37+00:00'::timestamptz),
            (1, 16, 5, '2021-01-14T16:05:32+00:00'::timestamptz),
            (1, 17, 0, '2021-06-08T11:00:40+00:00'::timestamptz),
            (1, 17, 1, '2021-07-06T12:01:34+00:00'::timestamptz),
            (1, 18, 0, '2021-11-30T09:16:29+00:00'::timestamptz),
            (1, 18, 1, '2021-12-10T08:23:00+00:00'::timestamptz),
            (1, 18, 2, '2022-02-28T10:42:45+00:00'::timestamptz),
            (1, 19, 0, '2022-06-07T09:42:18+00:00'::timestamptz),
            (1, 19, 1, '2022-07-27T09:25:33+00:00'::timestamptz),
            (1, 19, 2, '2022-08-05T11:57:05+00:00'::timestamptz),
            (1, 19, 3, '2022-12-07T08:17:18+00:00'::timestamptz),
            (1, 19, 4, '2023-03-14T12:56:18+00:00'::timestamptz),
            (1, 20, 0, '2023-06-02T08:36:17+00:00'::timestamptz),
            (1, 20, 1, '2023-06-12T13:25:51+00:00'::timestamptz),
            (1, 20, 2, '2023-09-20T09:02:57+00:00'::timestamptz),
            (1, 20, 3, '2023-12-04T12:10:32+00:00'::timestamptz),
            (1, 20, 4, '2023-12-07T12:56:20+00:00'::timestamptz),
            (1, 20, 5, '2024-04-23T11:54:12+00:00'::timestamptz),
            (1, 20, 6, '2024-04-29T12:40:45+00:00'::timestamptz),
            (1, 21, 0, '2024-06-13T08:24:03+00:00'::timestamptz),
            (1, 21, 1, '2024-08-08T12:24:45+00:00'::timestamptz),
            (1, 21, 2, '2024-10-22T09:58:55+00:00'::timestamptz),
            (1, 21, 3, '2024-10-23T12:28:15+00:00'::timestamptz),
            (1, 21, 4, '2024-12-03T10:12:57+00:00'::timestamptz),
            (1, 21, 5, '2025-03-25T12:14:58+00:00'::timestamptz),
            (1, 21, 6, '2025-06-17T11:10:28+00:00'::timestamptz),
            (1, 21, 7, '2025-06-30T09:32:16+00:00'::timestamptz),
            (1, 21, 8, '2025-07-17T12:04:02+00:00'::timestamptz),
            (1, 21, 9, '2025-09-30T11:58:43+00:00'::timestamptz),
            (1, 21, 10, '2025-10-07T09:17:23+00:00'::timestamptz),
            (1, 21, 11, '2025-12-09T12:23:30+00:00'::timestamptz),
            (26, 1, 0, '2026-03-24T12:11:04+00:00'::timestamptz),
            (26, 1, 1, '2026-04-01T09:06:36+00:00'::timestamptz),
            (26, 1, 2, '2026-04-09T10:12:23+00:00'::timestamptz),
            (26, 2, 0, '2026-06-16T12:03:33+00:00'::timestamptz),
            (26, 3, 0, '2026-09-15T11:23:02+00:00'::timestamptz)
        ) AS timestamps(major, minor, patch, released_at)
        WHERE v.edition = 'Java' AND v.released_at IS NULL
          AND (v.major_version, v.minor_version, v.patch_number) = (timestamps.major, timestamps.minor, timestamps.patch)
    """)
    op.execute("ALTER TABLE versions ENABLE TRIGGER versions_capture_edit")
    op.execute("""
CREATE FUNCTION public.backfill_build_compatibility(target_edition text) RETURNS bigint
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
        WHERE edition = target_edition
        WINDOW release_order AS (ORDER BY major_version, minor_version, patch_number)
    ), candidates AS (
        SELECT b.id, b.submission_time
        FROM public.builds b
        WHERE (
            lower(btrim(b.version_spec)) = lower(target_edition)
            OR (
                nullif(btrim(b.version_spec), '') IS NULL AND target_edition = 'Java'
                AND b.extra_info -> 'source_submission' ->> 'origin' IN ('paper', 'fabric')
            )
        )
          AND NOT EXISTS (SELECT 1 FROM public.build_versions WHERE build_id = b.id)
          AND NOT EXISTS (SELECT 1 FROM public.build_version_reports WHERE build_id = b.id)
          AND (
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
    $$;
""")
    op.execute("SELECT public.backfill_build_compatibility('Java')")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.backfill_build_compatibility(text)")
