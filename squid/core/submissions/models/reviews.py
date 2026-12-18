"""Durable inputs to new-build and edit reviews."""

from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC


class BuildSubmission(Base, kw_only=True):
    """A submitted version, retained independently of its draft and voting session."""

    __tablename__ = "build_submissions"
    __table_args__ = (
        CheckConstraint(
            "(edit_vote_id IS NULL AND base_revision IS NULL) OR "
            "(finalization_job_id IS NULL AND edit_vote_id IS NOT NULL AND base_revision IS NOT NULL AND base_revision > 0)",
            name="build_submissions_origin_check",
        ),
        Index(
            "build_submissions_new_build_idx", "build_id", unique=True, postgresql_where=text("edit_vote_id IS NULL")
        ),
        Index("build_submissions_build_idx", "build_id"),
        Index("build_submissions_submitter_idx", "submitter_account_id", "submitted_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"), default_factory=uuid4)
    build_id: Mapped[int] = mapped_column(BigInteger)
    submitter_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    submitted_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), default_factory=Instant.now)
    finalization_job_id: Mapped[UUID | None] = mapped_column(unique=True, default=None)
    edit_vote_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, default=None)
    base_revision: Mapped[int | None] = mapped_column(BigInteger, default=None)
    content: Mapped[dict[str, object]] = mapped_column(JSONB)
    decision: Mapped[str] = mapped_column(Text, default="pending", server_default=text("'pending'"))
    decided_revision: Mapped[int | None] = mapped_column(BigInteger, default=None)
    # Superseded by conversation events and kept only while the previous release can still
    # write it; drop it in the next migration (docs/plans/case-conversations.md).
    feedback: Mapped[str | None] = mapped_column(Text, default=None)

    @property
    def visible_content(self) -> dict[str, object]:
        """Return submitted facts visible to the owner, omitting private execution inputs."""
        if self.edit_vote_id is not None:
            patch = self.content.get("patch")
            return (
                {key: value for key, value in patch.items() if key not in {"credits", "extra_info"}}
                if isinstance(patch, dict)
                else {}
            )
        spec = self.content.get("spec")
        if not isinstance(spec, dict):
            return {}
        details = details if isinstance(details := spec.get("details"), dict) else {}
        facts = {
            key: spec.get(key)
            for key in (
                "category",
                "display_name",
                "description",
                "compatibility",
                "dimensions",
                "dimensions_approximate",
                "reported_volume",
                "reported_volume_approximate",
                "version_spec",
                "completion_time",
            )
        }
        facts |= {key: value for key, value in details.items() if key != "parameterization"}
        facts["tags"] = self.content.get("tags")
        # Sizes read better as named sides than as a bare list.
        for key in ("dimensions", "door_dimensions"):
            if isinstance(sides := facts.get(key), list) and len(sides) == 3:
                facts[key] = dict(zip(("width", "height", "depth"), sides, strict=True))
        return {
            key: value
            for key, value in facts.items()
            if value is not None and (not key.endswith("_approximate") or value is True)
        }
