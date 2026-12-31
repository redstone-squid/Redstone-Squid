"""SQLAlchemy Minecraft version models."""

from dataclasses import replace

from sqlalchemy import CheckConstraint, ColumnElement, Index, Integer, SmallInteger, Text, UniqueConstraint, and_, text
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.errors import DataIntegrityError
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC
from squid.core.versions.domain import Edition, MinecraftVersion


class Version(Base):
    """A version of Minecraft that a build is compatible with."""

    __tablename__ = "versions"
    __table_args__ = (
        UniqueConstraint("edition", "id", name="versions_edition_id_key"),
        UniqueConstraint("edition", "sort_order", name="versions_sort_order_key"),
        Index("versions_label_key", "edition", text("lower(label)"), unique=True),
        CheckConstraint("edition IN ('Java', 'Bedrock')", name="versions_edition_check"),
        CheckConstraint(
            "(release_kind = 'release' AND label ~ '^[0-9]+[.][0-9]+[.][0-9]+$') OR (release_kind = 'beta' AND edition = 'Java' AND label ~ '^Beta [0-9]+[.][0-9]+([.][0-9]+)?(_[0-9]+)?$')",
            name="versions_kind_check",
        ),
    )
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, init=False)
    edition: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer)
    release_kind: Mapped[str] = mapped_column(Text, default="release", server_default="release")
    data_version: Mapped[int | None] = mapped_column(Integer, default=None)
    """Minecraft's world-format number, used when retargeting schematics.

    None means no data version is recorded. Bedrock and early Java releases do not
    have one.
    """

    released_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    breaks_compatibility: Mapped[bool] = mapped_column(default=False, server_default="false")

    @property
    def release(self) -> MinecraftVersion:
        if self.edition != "Java" and self.edition != "Bedrock":
            msg = f"Unsupported Minecraft edition in database: {self.edition!r}"
            raise DataIntegrityError(msg, context={"edition": self.edition})
        return replace(
            MinecraftVersion.parse(self.label, self.edition),
            position=self.sort_order,
            breaks_compatibility=self.breaks_compatibility,
        )

    @classmethod
    def numbered(cls, number: str, edition: Edition | None = None) -> ColumnElement[bool]:
        """Match the release written as `number`, such as 1.21.5 or Beta 1.7.3, in one edition or both.

        Raises:
            InvalidVersionError: `number` is not a release number.
        """
        labelled = cls.label == MinecraftVersion.parse(number, edition).number
        return labelled if edition is None else and_(cls.edition == edition, labelled)

    @property
    def name(self) -> str:
        """The release as users write it, e.g. "Java 1.21.5"."""
        return f"{self.edition} {self.label}"
