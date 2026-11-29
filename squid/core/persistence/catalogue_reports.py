"""Catalogue accuracy reports bound to the current transaction."""

from collections.abc import Callable

from sqlalchemy import BigInteger, ForeignKey, Index, String, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from squid.core.persistence.base import Base


class CatalogueReport(Base, kw_only=True):
    """A reported catalogue inaccuracy, retained after review."""

    __tablename__ = "catalogue_reports"
    __table_args__ = (Index("catalogue_reports_pending_idx", "resolved", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, init=False)
    target: Mapped[str] = mapped_column(String(10))
    target_id: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(2000))
    reporter_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("accounts.id", ondelete="SET NULL"))
    reviewer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("accounts.id", ondelete="SET NULL"), default=None
    )
    resolved: Mapped[bool] = mapped_column(default=False)


class CatalogueReportRepository:
    def __init__(self, session: Callable[[], AsyncSession]) -> None:
        self._session = session

    async def add(self, report: CatalogueReport) -> int:
        session = self._session()
        session.add(report)
        await session.flush()
        return report.id

    async def pending(self, after: int, offset: int, limit: int) -> list[CatalogueReport]:
        query = select(CatalogueReport).where(CatalogueReport.resolved.is_(False), CatalogueReport.id > after)
        return list(await self._session().scalars(query.order_by(CatalogueReport.id).offset(offset).limit(limit)))

    async def resolve(self, report_id: int, reviewer_id: int) -> bool:
        query = update(CatalogueReport).where(CatalogueReport.id == report_id, CatalogueReport.resolved.is_(False))
        return (
            await self._session().scalar(
                query.values(resolved=True, reviewer_id=reviewer_id).returning(CatalogueReport.id)
            )
            is not None
        )
