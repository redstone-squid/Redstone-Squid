"""Let members report that another build should hold a record.

Such a report points at the record instead of a build, so a report now has exactly one of them.
"""

from alembic import op

revision = "e3b8c5a1d974"
down_revision = "a6c4e917b2d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE public.catalogue_reports
            ALTER COLUMN build_id DROP NOT NULL,
            ADD COLUMN record_id bigint
                CONSTRAINT catalogue_reports_record_id_fkey
                REFERENCES public.record_timeline_titles(id) ON DELETE CASCADE,
            DROP CONSTRAINT catalogue_reports_kind_check,
            ADD CONSTRAINT catalogue_reports_kind_check
                CHECK (kind IN ('incorrect_data', 'invalid', 'wrong_category', 'better_build')),
            ADD CONSTRAINT catalogue_reports_subject_check CHECK (
                (kind = 'better_build') = (record_id IS NOT NULL) AND (build_id IS NULL) = (record_id IS NOT NULL)
            );
        CREATE UNIQUE INDEX catalogue_reports_open_record_reporter_key
            ON public.catalogue_reports (record_id, reporter_id) WHERE status = 'open' AND record_id IS NOT NULL;
        COMMENT ON TABLE public.catalogue_reports IS
            'A member''s report that a published build is wrong or that another build should hold a record, retained after review.';
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX public.catalogue_reports_open_record_reporter_key;
        DELETE FROM public.catalogue_reports WHERE record_id IS NOT NULL;
        ALTER TABLE public.catalogue_reports
            DROP CONSTRAINT catalogue_reports_subject_check,
            DROP CONSTRAINT catalogue_reports_kind_check,
            ADD CONSTRAINT catalogue_reports_kind_check
                CHECK (kind IN ('incorrect_data', 'invalid', 'wrong_category')),
            DROP COLUMN record_id,
            ALTER COLUMN build_id SET NOT NULL;
        COMMENT ON TABLE public.catalogue_reports IS 'A member''s report that a published build is wrong, retained after review.';
    """)
