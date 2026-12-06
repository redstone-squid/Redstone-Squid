"""Retained inference inputs, worker claims, and candidate results."""

from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ColumnElement, ForeignKey, Integer, Text, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as SQLUUID
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.errors import JSONValue
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC


class SubmissionInferenceRun(Base, kw_only=True):
    """Private inference inputs, candidate results, and the current expiring worker claim."""

    __tablename__ = "submission_inference_runs"
    __table_args__ = (
        CheckConstraint("state IN ('processing', 'failed', 'completed')", name="submission_inference_runs_state_check"),
    )
    id: Mapped[UUID] = mapped_column(SQLUUID(as_uuid=True), primary_key=True)
    owner_account_id: Mapped[int] = mapped_column(Integer, ForeignKey("accounts.id", ondelete="RESTRICT"), index=True)
    inputs: Mapped[dict[str, JSONValue]] = mapped_column(JSONB)
    state: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[Instant | None] = mapped_column(InstantUTC(), index=True)
    """Null while a candidate still needs a category from staff."""
    claim_token: Mapped[UUID | None] = mapped_column(SQLUUID(as_uuid=True))
    claim_expires_at: Mapped[Instant | None] = mapped_column(InstantUTC())
    candidates: Mapped[list[dict[str, JSONValue]]] = mapped_column(JSONB, default_factory=list)

    @classmethod
    def unexpired(cls, now: Instant | ColumnElement[Any]) -> ColumnElement[bool]:
        """Match runs whose expiry has not passed at `now`, an instant or SQL time expression."""
        return or_(cls.expires_at.is_(None), cls.expires_at > now)
