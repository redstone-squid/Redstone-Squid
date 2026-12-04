"""Give reports a kind and an outcome, and point them only at builds.

Existing build reports become incorrect-data reports with their reason as the note. Record
reports are dropped: a wrong record comes from wrong build data, so they are reported on builds.
"""

from alembic import op

revision = "c4a7e9d1f582"
down_revision = "b9e5d3c7f214"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DELETE FROM public.catalogue_reports r
        WHERE r.target <> 'build' OR NOT EXISTS (SELECT 1 FROM public.builds b WHERE b.id = r.target_id);
        DROP INDEX public.catalogue_reports_pending_idx;
        ALTER TABLE public.catalogue_reports RENAME COLUMN target_id TO build_id;
        ALTER TABLE public.catalogue_reports RENAME COLUMN reason TO note;
        ALTER TABLE public.catalogue_reports
            DROP COLUMN target,
            ALTER COLUMN note DROP NOT NULL,
            ADD COLUMN kind text NOT NULL DEFAULT 'incorrect_data',
            ADD COLUMN category text,
            ADD COLUMN created_at timestamptz NOT NULL DEFAULT now(),
            ADD COLUMN status text NOT NULL DEFAULT 'open',
            ADD COLUMN resolved_at timestamptz,
            ADD CONSTRAINT catalogue_reports_build_id_fkey
                FOREIGN KEY (build_id) REFERENCES public.builds(id) ON DELETE CASCADE;
        UPDATE public.catalogue_reports SET status = 'actioned', resolved_at = now() WHERE resolved;
        ALTER TABLE public.catalogue_reports
            DROP COLUMN resolved,
            ALTER COLUMN kind DROP DEFAULT,
            ADD CONSTRAINT catalogue_reports_kind_check
                CHECK (kind IN ('incorrect_data', 'invalid', 'wrong_category')),
            ADD CONSTRAINT catalogue_reports_status_check CHECK (status IN ('open', 'actioned', 'dismissed')),
            ADD CONSTRAINT catalogue_reports_category_check CHECK ((kind = 'wrong_category') = (category IS NOT NULL)),
            ADD CONSTRAINT catalogue_reports_resolved_check CHECK ((status = 'open') = (resolved_at IS NULL));
        CREATE UNIQUE INDEX catalogue_reports_open_reporter_key
            ON public.catalogue_reports (build_id, kind, reporter_id) WHERE status = 'open';
        CREATE INDEX catalogue_reports_open_idx ON public.catalogue_reports (build_id, kind, id) WHERE status = 'open';
        COMMENT ON TABLE public.catalogue_reports IS 'A member''s report that a published build is wrong, retained after review.';
        COMMENT ON COLUMN public.catalogue_reports.category IS 'The category the reporter thinks the build belongs in.';
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX public.catalogue_reports_open_idx;
        DROP INDEX public.catalogue_reports_open_reporter_key;
        ALTER TABLE public.catalogue_reports
            DROP CONSTRAINT catalogue_reports_build_id_fkey,
            DROP CONSTRAINT catalogue_reports_kind_check,
            DROP CONSTRAINT catalogue_reports_status_check,
            DROP CONSTRAINT catalogue_reports_category_check,
            DROP CONSTRAINT catalogue_reports_resolved_check,
            ADD COLUMN target varchar(10) NOT NULL DEFAULT 'build',
            ADD COLUMN resolved boolean NOT NULL DEFAULT false;
        UPDATE public.catalogue_reports SET resolved = status <> 'open', note = coalesce(note, kind);
        ALTER TABLE public.catalogue_reports
            DROP COLUMN kind,
            DROP COLUMN category,
            DROP COLUMN created_at,
            DROP COLUMN status,
            DROP COLUMN resolved_at,
            ALTER COLUMN note SET NOT NULL,
            ALTER COLUMN target DROP DEFAULT,
            ALTER COLUMN resolved DROP DEFAULT;
        ALTER TABLE public.catalogue_reports RENAME COLUMN note TO reason;
        ALTER TABLE public.catalogue_reports RENAME COLUMN build_id TO target_id;
        CREATE INDEX catalogue_reports_pending_idx ON public.catalogue_reports (resolved, id);
        COMMENT ON TABLE public.catalogue_reports IS 'A reported catalogue inaccuracy, retained after review.';
    """)
