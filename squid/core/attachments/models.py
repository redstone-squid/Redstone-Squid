"""Private originals retained independently of drafts and processing jobs."""

from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC


class Attachment(Base, kw_only=True):
    """An original file shared by every draft or build referencing its source UUID."""

    __tablename__ = "attachments"
    __table_args__ = (
        CheckConstraint("byte_size > 0", name="attachments_size_positive"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="attachments_sha256_check"),
        UniqueConstraint("id", "sha256", name="attachments_id_sha256_key"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(Text)
    object_key: Mapped[str] = mapped_column(Text, unique=True)
    byte_size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(Text)
    source_message_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    source_attachment_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    created_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)
