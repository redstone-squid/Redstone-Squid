"""Stored reports against published builds and records."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.builds.domain import BuildCategory
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC, StrEnumText
from squid.core.reports.domain import ReportKind, ReportStatus


class CatalogueReport(Base, kw_only=True):
    """A visitor's report that a published build is wrong or that another build should hold a record, retained after review."""

    __tablename__ = "catalogue_reports"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('incorrect_data', 'invalid', 'wrong_category', 'better_build')",
            name="catalogue_reports_kind_check",
        ),
        CheckConstraint(
            "(kind = 'better_build') = (record_id IS NOT NULL) AND (build_id IS NULL) = (record_id IS NOT NULL)",
            name="catalogue_reports_subject_check",
        ),
        CheckConstraint("status IN ('open', 'actioned', 'dismissed')", name="catalogue_reports_status_check"),
        CheckConstraint("(kind = 'wrong_category') = (category IS NOT NULL)", name="catalogue_reports_category_check"),
        CheckConstraint("(status = 'open') = (resolved_at IS NULL)", name="catalogue_reports_resolved_check"),
        CheckConstraint(
            "cleanup_revision IS NULL OR (cleanup_revision > 0 AND kind = 'incorrect_data' AND reporter_id IS NULL)",
            name="catalogue_reports_cleanup_revision_check",
        ),
        Index(
            "catalogue_reports_cleanup_revision_key",
            "build_id",
            "cleanup_revision",
            unique=True,
            postgresql_where=text("cleanup_revision IS NOT NULL"),
        ),
        # A reporter refines their open report instead of filing it twice.
        Index(
            "catalogue_reports_open_reporter_key",
            "build_id",
            "kind",
            "reporter_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index(
            "catalogue_reports_open_record_reporter_key",
            "record_id",
            "reporter_id",
            unique=True,
            postgresql_where=text("status = 'open' AND record_id IS NOT NULL"),
        ),
        Index("catalogue_reports_open_idx", "build_id", "kind", "id", postgresql_where=text("status = 'open'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, init=False)
    # A better-build report names the record; every other kind names the build.
    build_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("builds.id", ondelete="CASCADE"), default=None)
    record_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("record_timeline_titles.id", ondelete="CASCADE"), default=None
    )
    kind: Mapped[ReportKind] = mapped_column(StrEnumText(ReportKind))
    category: Mapped[BuildCategory | None] = mapped_column(StrEnumText(BuildCategory), default=None)
    """The category the reporter thinks the build belongs in."""
    note: Mapped[str | None] = mapped_column(String(2000), default=None)
    # None for a signed-out visitor or a deleted account.
    reporter_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("accounts.id", ondelete="SET NULL"))
    cleanup_revision: Mapped[int | None] = mapped_column(BigInteger, default=None)
    """The build revision inspected by the description cleanup, if it filed this report."""
    created_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)
    status: Mapped[ReportStatus] = mapped_column(
        StrEnumText(ReportStatus), default=ReportStatus.OPEN, server_default=ReportStatus.OPEN.value
    )
    reviewer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("accounts.id", ondelete="SET NULL"), default=None
    )
    resolution_id: Mapped[UUID | None] = mapped_column(default=None)
    resolved_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)


@dataclass(frozen=True, slots=True)
class ReportGroup:
    """Every open report of one kind against one build or record, oldest first. Moderators decide them together.

    Exactly one of `build_id` and `record_id` is set, as on its reports.
    """

    build_id: int | None
    record_id: int | None
    kind: ReportKind
    reports: tuple[CatalogueReport, ...]
