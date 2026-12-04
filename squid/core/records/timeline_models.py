"""Store record results shared across releases and their reconstructed history.

A null `releases` holds the all-time scope.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    cast,
    literal,
    text,
)
from sqlalchemy.dialects.postgresql import INT4MULTIRANGE, JSONB, TSTZRANGE, ExcludeConstraint, Range
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement
from whenever import Instant

from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC


class TimelineTitle(Base, kw_only=True):
    """One criterion and category shared by an edition's release timelines."""

    __tablename__ = "record_timeline_titles"
    __table_args__ = (
        UniqueConstraint("build_kind", "edition", "category_key", "base_title", name="record_timeline_titles_identity"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    """Titles that existed before the merge keep their all-time record's ID."""
    build_kind: Mapped[str] = mapped_column(Text)
    edition: Mapped[str] = mapped_column(Text)
    category_key: Mapped[str] = mapped_column(Text)
    base_title: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[bytes] = mapped_column(LargeBinary)
    """A digest of the title's periods, empty while it has none."""
    input_generation: Mapped[int | None] = mapped_column(
        BigInteger,
        default=None,
        comment="The input generation that last published the title's category; older batches leave it alone.",
    )


class TimelineOutcome(Base, kw_only=True):
    """One distinct record result shared across periods and releases."""

    __tablename__ = "record_timeline_outcomes"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    digest: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)


class TimelineOutcomeBuild(Base, kw_only=True):
    """A build that holds or ties an outcome, so a build's standings can be found."""

    __tablename__ = "record_timeline_outcome_builds"
    __table_args__ = (Index("record_timeline_outcome_builds_build_idx", "build_id"),)

    outcome_id: Mapped[int] = mapped_column(
        ForeignKey("record_timeline_outcomes.id", ondelete="CASCADE"), primary_key=True
    )
    # No foreign key to builds: archived outcomes outlive deleted builds.
    build_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tied: Mapped[bool] = mapped_column(Boolean)
    """Whether the build ties the holders rather than holding."""


class TimelinePeriod(Base, kw_only=True):
    """An outcome during a holder period for a set of exact version IDs."""

    __tablename__ = "record_timeline_periods"
    __table_args__ = (
        Index("record_timeline_periods_outcome_idx", "outcome_id"),
        ExcludeConstraint(
            ("title_id", "="), ("releases", "&&"), ("held_during", "&&"), name="record_timeline_periods_no_overlap"
        ),
        ExcludeConstraint(
            ("title_id", "="),
            ("held_during", "&&"),
            where="releases IS NULL",
            name="record_timeline_periods_all_time_no_overlap",
        ),
        CheckConstraint(
            "(releases IS NULL OR NOT isempty(releases)) AND NOT isempty(held_during) "
            "AND lower_inc(held_during) AND NOT upper_inc(held_during)",
            name="record_timeline_periods_bounds",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    title_id: Mapped[int] = mapped_column(ForeignKey("record_timeline_titles.id", ondelete="CASCADE"))
    outcome_id: Mapped[int] = mapped_column(ForeignKey("record_timeline_outcomes.id"))
    held_during: Mapped[Range[datetime]] = mapped_column(TSTZRANGE)
    releases: Mapped[list[Range[int]] | None] = mapped_column(INT4MULTIRANGE)


class TimelineCurrent(Base, kw_only=True):
    """Current outcomes include builds whose completion date is unknown."""

    __tablename__ = "record_timeline_current"
    __table_args__ = (
        Index("record_timeline_current_outcome_idx", "outcome_id"),
        ExcludeConstraint(("title_id", "="), ("releases", "&&"), name="record_timeline_current_no_overlap"),
        Index(
            "record_timeline_current_all_time_key",
            "title_id",
            unique=True,
            postgresql_where=text("releases IS NULL"),
        ),
        CheckConstraint("NOT isempty(releases)", name="record_timeline_current_releases"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    title_id: Mapped[int] = mapped_column(ForeignKey("record_timeline_titles.id", ondelete="CASCADE"))
    outcome_id: Mapped[int] = mapped_column(ForeignKey("record_timeline_outcomes.id"))
    releases: Mapped[list[Range[int]] | None] = mapped_column(INT4MULTIRANGE)


class TimelinePublication(Base, kw_only=True):
    """A snapshot of the releases and outcomes shown for a title."""

    __tablename__ = "record_timeline_publications"
    __table_args__ = (Index("record_timeline_publications_title_time_idx", "title_id", "published_at", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    title_id: Mapped[int] = mapped_column(ForeignKey("record_timeline_titles.id", ondelete="RESTRICT"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("record_computation_runs.id", ondelete="RESTRICT"))
    published_at: Mapped[Instant] = mapped_column(InstantUTC())


class TimelinePublishedOutcome(Base, kw_only=True):
    """One outcome shared by the releases inside an archived publication."""

    __tablename__ = "record_timeline_published_outcomes"
    __table_args__ = (
        Index("record_timeline_published_outcomes_outcome_idx", "outcome_id"),
        CheckConstraint("NOT isempty(releases)", name="record_timeline_published_outcomes_releases"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    publication_id: Mapped[int] = mapped_column(
        ForeignKey("record_timeline_publications.id", ondelete="RESTRICT"), index=True
    )
    outcome_id: Mapped[int] = mapped_column(ForeignKey("record_timeline_outcomes.id"))
    releases: Mapped[list[Range[int]] | None] = mapped_column(INT4MULTIRANGE)


def in_scope(
    model: type[TimelineCurrent | TimelinePeriod | TimelinePublishedOutcome], version_id: int | None
) -> ColumnElement[bool]:
    """Match a model's rows in one scope: all-time when `version_id` is None, otherwise one release."""
    if version_id is None:
        return model.releases.is_(None)
    return model.releases.contains(cast(literal(version_id), Integer))
