"""Seed the historical Java Edition Beta releases."""

from alembic import op
from sqlalchemy import bindparam, text

revision = "559e0a7d3c42"
down_revision = "b12cff40a0e9"
branch_labels = None
depends_on = None

# Public releases from https://minecraft.wiki/w/Java_Edition_version_history#Beta.
# Dates without a release time are stored at midnight UTC.
_RELEASES = (
    ("Beta 1.0", "2010-12-20"),
    ("Beta 1.0_01", "2010-12-20"),
    ("Beta 1.0.2", "2010-12-21"),
    ("Beta 1.1", "2010-12-22"),
    ("Beta 1.1_01", "2010-12-22"),
    ("Beta 1.1_02", "2010-12-22"),
    ("Beta 1.2", "2011-01-13"),
    ("Beta 1.2_01", "2011-01-14"),
    ("Beta 1.2_02", "2011-01-21"),
    ("Beta 1.3", "2011-02-22"),
    ("Beta 1.3_01", "2011-02-23"),
    ("Beta 1.4", "2011-03-31"),
    ("Beta 1.4_01", "2011-04-05"),
    ("Beta 1.5", "2011-04-19"),
    ("Beta 1.5_01", "2011-04-20"),
    ("Beta 1.5_02", "2011-04-20"),
    ("Beta 1.6", "2011-05-26"),
    ("Beta 1.6.1", "2011-05-26"),
    ("Beta 1.6.2", "2011-05-26"),
    ("Beta 1.6.3", "2011-05-26"),
    ("Beta 1.6.4", "2011-05-26"),
    ("Beta 1.6.5", "2011-05-28"),
    ("Beta 1.6.6", "2011-05-31"),
    ("Beta 1.7", "2011-06-30"),
    ("Beta 1.7_01", "2011-06-30"),
    ("Beta 1.7.2", "2011-07-01"),
    ("Beta 1.7.3", "2011-07-08"),
    ("Beta 1.8", "2011-09-14"),
    ("Beta 1.8.1", "2011-09-15"),
)


def upgrade() -> None:
    op.execute("SELECT pg_advisory_xact_lock(hashtextextended('build compatibility', 0))")
    # Leave the same room between releases as the numbered catalogue does.
    for offset, (label, day) in enumerate(reversed(_RELEASES), start=1):
        op.execute(
            text("""
                INSERT INTO public.versions (edition, label, release_kind, sort_order, released_at)
                SELECT 'Java', :label, 'beta',
                    coalesce(min(sort_order), 1024) - :offset * 1024, CAST(:released_at AS timestamptz)
                FROM public.versions
                WHERE edition = 'Java' AND release_kind = 'release'
            """).bindparams(label=label, offset=offset, released_at=f"{day}T00:00:00+00:00")
        )


def downgrade() -> None:
    op.execute(
        text(
            "DELETE FROM public.versions WHERE edition = 'Java' AND release_kind = 'beta' AND label IN :labels"
        ).bindparams(bindparam("labels", tuple(label for label, _ in _RELEASES), expanding=True))
    )
