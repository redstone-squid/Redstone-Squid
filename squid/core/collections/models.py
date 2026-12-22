from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, Text, UniqueConstraint, desc, text
from sqlalchemy.orm import Mapped, mapped_column

from squid.core.persistence.base import Base
from squid.core.persistence.mixins import AuditTimestampsMixin, CreatedAtMixin


class CollectionVisibility(StrEnum):
    PRIVATE = "private"
    UNLISTED = "unlisted"
    PUBLIC = "public"


class Collection(AuditTimestampsMixin, Base, kw_only=True):
    """An account's ordered catalogue collection."""

    __tablename__ = "collections"
    __table_args__ = (
        CheckConstraint("length(btrim(title)) BETWEEN 1 AND 160", name="collections_title_length"),
        CheckConstraint("length(description) <= 500", name="collections_description_length"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default_factory=uuid4)
    owner_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(Text)
    visibility: Mapped[CollectionVisibility] = mapped_column(
        Enum(
            CollectionVisibility,
            values_callable=lambda members: [member.value for member in members],
            native_enum=False,
            create_constraint=True,
            name="collections_visibility_check",
        ),
        default=CollectionVisibility.PRIVATE,
    )
    description: Mapped[str | None] = mapped_column(Text, default=None)
    revision: Mapped[int] = mapped_column(default=1)


class CollectionEntry(Base, kw_only=True):
    """One position and note referring to a single catalogue object."""

    __tablename__ = "collection_entries"
    __table_args__ = (
        CheckConstraint("num_nonnulls(build_id, record_id, creator_id, tag_id) = 1", name="collection_entries_target"),
        UniqueConstraint(
            "collection_id", "position", name="collection_entries_order", deferrable=True, initially="DEFERRED"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default_factory=uuid4)
    collection_id: Mapped[UUID] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"))
    position: Mapped[int]
    note: Mapped[str | None] = mapped_column(Text, default=None)
    build_id: Mapped[int | None] = mapped_column(ForeignKey("builds.id", ondelete="CASCADE"), default=None, index=True)
    record_id: Mapped[int | None] = mapped_column(
        ForeignKey("record_timeline_titles.id", ondelete="CASCADE"), default=None, index=True
    )
    creator_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), default=None, index=True
    )
    tag_id: Mapped[int | None] = mapped_column(
        ForeignKey("tag_definitions.id", ondelete="CASCADE"), default=None, index=True
    )


class BuildFavourite(CreatedAtMixin, Base, kw_only=True):
    """A private build bookmark owned by an account."""

    __tablename__ = "build_favourites"
    __table_args__ = (Index("ix_build_favourites_newest", "account_id", desc("created_at"), desc("build_id")),)

    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    build_id: Mapped[int] = mapped_column(ForeignKey("builds.id", ondelete="CASCADE"), primary_key=True, index=True)


class CatalogueListing(StrEnum):
    BUILDS = "builds"
    RECORDS = "records"


class SavedFilter(CreatedAtMixin, Base, kw_only=True):
    """A named filter an account keeps for one of the website's listings."""

    __tablename__ = "saved_filters"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) BETWEEN 1 AND 80", name="saved_filters_name_length"),
        CheckConstraint("length(query) <= 4000", name="saved_filters_query_length"),
        UniqueConstraint("account_id", "listing", "name", name="saved_filters_name_key"),
        Index("saved_filters_default_key", "account_id", "listing", unique=True, postgresql_where=text("is_default")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default_factory=uuid4)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    listing: Mapped[CatalogueListing] = mapped_column(
        Enum(
            CatalogueListing,
            values_callable=lambda members: [member.value for member in members],
            native_enum=False,
            create_constraint=True,
            name="saved_filters_listing_check",
        )
    )
    name: Mapped[str] = mapped_column(Text)
    query: Mapped[str] = mapped_column(Text)
    """The listing page's URL query. The website drops fields it no longer knows when opening it."""
    is_default: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    """Whether the website's link to the listing opens this filter."""
