"""Store record results shared across releases and their reconstructed history.

A null `releases` holds the all-time scope.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, ClassVar
from typing import cast as type_cast
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    and_,
    any_,
    case,
    cast,
    false,
    func,
    literal,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, INT4MULTIRANGE, JSONB, TSTZRANGE, ExcludeConstraint, Range
from sqlalchemy.engine import Row
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql.elements import ColumnElement, SQLColumnExpression
from whenever import Instant

from squid.core.builds.domain import FLIPPABLE_ORIENTATIONS
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC
from squid.core.records.domain.categories import (
    CategoryIdentity,
    CategoryShape,
    DoorShape,
    ExtenderShape,
    FlightShape,
    PatternShape,
)
from squid.core.schematics.domain.flight import Flight
from squid.core.versions.domain import Edition


class RecordListingRevision(Base, kw_only=True):
    """A source table's revision for cached record catalogue reads."""

    __tablename__ = "record_listing_revisions"

    source: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[UUID] = mapped_column(server_default=func.gen_random_uuid(), init=False)


class RecordCategory(Base, kw_only=True):
    """One `CategoryIdentity`, stored as columns so listings can filter and sort by them.

    Doors fill the `door_` columns and extenders `extender_length`; both use `orientation`, and so
    does a flying machine for its `Flight`.
    Door axes are null for a size without fixed dimensions, such as `variable`.
    """

    __tablename__ = "record_categories"
    # Categories that differ only in door size or extender length form one series.
    SERIES_COLUMNS: ClassVar[tuple[str, ...]] = (
        "build_kind",
        "edition",
        "orientation",
        "pattern_ids",
        "pattern_names",
        "restriction_ids",
        "restriction_values",
    )
    IDENTITY_COLUMNS: ClassVar[tuple[str, ...]] = (
        *SERIES_COLUMNS,
        "door_size",
        "door_width",
        "door_height",
        "door_depth",
        "extender_length",
    )
    """Everything `identity_from` reads."""
    __table_args__ = (
        UniqueConstraint(
            "build_kind",
            "edition",
            "door_size",
            "extender_length",
            "orientation",
            "pattern_ids",
            "pattern_names",
            "restriction_ids",
            "restriction_values",
            postgresql_nulls_not_distinct=True,
            name="record_categories_identity",
        ),
        Index(
            "record_categories_series_idx",
            *SERIES_COLUMNS,
            "id",
        ),
        {"comment": "One record category identity, stored as columns."},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    build_kind: Mapped[str] = mapped_column(Text)
    edition: Mapped[str] = mapped_column(Text)
    door_size: Mapped[str | None] = mapped_column(Text)
    door_width: Mapped[int | None] = mapped_column(Integer)
    door_height: Mapped[int | None] = mapped_column(Integer)
    door_depth: Mapped[int | None] = mapped_column(Integer)
    extender_length: Mapped[int | None] = mapped_column(Integer)
    orientation: Mapped[str] = mapped_column(Text)
    pattern_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger))
    pattern_names: Mapped[list[str]] = mapped_column(ARRAY(Text))
    """Legacy extender types stored by name; empty when `pattern_ids` names them."""
    restriction_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger))
    restriction_values: Mapped[list[tuple[int, str, str]]] = mapped_column(JSONB)
    """`[tag_id, operator, value]` triples, in `CategoryIdentity.restriction_values` order."""
    trapdoor: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    """Whether `restriction_ids` holds the trapdoor restriction, which people see as a door type."""
    catalogue_order: Mapped[str] = mapped_column(
        Text,
        Computed(
            "lpad((cardinality(restriction_ids) - trapdoor::integer)::text, 10, '0')"
            " || lpad(coalesce(coalesce(door_width, extender_length)::text, '9999999999'), 10, '0')"
            " || lpad(coalesce(door_height::text, '9999999999'), 10, '0')"
            " || lpad(coalesce(door_depth, 1)::text, 10, '0')",
            persisted=True,
        ),
        init=False,
        comment="Fewer restrictions besides trapdoor first, then smaller openings or lengths; fixed width for string cursors.",
    )

    @hybrid_property
    def door_type(self) -> str:
        """What people call the door: `Trapdoor`, or else its orientation."""
        return "Trapdoor" if self.trapdoor else self.orientation

    @door_type.inplace.expression
    @classmethod
    def _door_type(cls) -> ColumnElement[str]:
        return case((cls.trapdoor, "Trapdoor"), else_=cls.orientation)

    @staticmethod
    def values(identity: CategoryIdentity) -> dict[str, object]:
        """The column values that store `identity`."""
        shape = identity.shape
        door = shape if isinstance(shape, DoorShape | PatternShape) else None
        opening = door.opening if door is not None else None
        return {
            "build_kind": identity.kind.value,
            "edition": identity.edition,
            "door_size": door.size if door is not None else None,
            "door_width": opening[0] if opening else None,
            "door_height": opening[1] if opening else None,
            "door_depth": opening[2] if opening else None,
            "extender_length": shape.length if isinstance(shape, ExtenderShape) else None,
            "orientation": shape.orientation,
            "pattern_ids": list(shape.pattern_ids),
            "pattern_names": list(shape.pattern_names) if isinstance(shape, ExtenderShape) else [],
            "restriction_ids": list(identity.restriction_ids),
            "restriction_values": [list(value) for value in identity.restriction_values],
        }

    @classmethod
    def stores(cls, identity: CategoryIdentity) -> ColumnElement[bool]:
        """Whether the row stores `identity`."""
        return and_(*(getattr(cls, name).is_not_distinct_from(value) for name, value in cls.values(identity).items()))

    @property
    def identity(self) -> CategoryIdentity:
        return self.identity_from(self)

    @staticmethod
    def identity_from(row: RecordCategory | Row[*tuple[Any, ...]]) -> CategoryIdentity:
        """Read the identity from a category, or from plain columns when there are too many to load as objects."""
        shape: CategoryShape
        if row.build_kind == "utility":
            shape = PatternShape(tuple(row.pattern_ids))
        elif row.build_kind == "entrance":
            assert row.door_width is not None and row.door_height is not None and row.door_depth is not None
            shape = PatternShape(tuple(row.pattern_ids), (row.door_width, row.door_height, row.door_depth))
        elif row.build_kind == "flying_machine":
            shape = FlightShape(Flight(row.orientation))
        elif row.door_size is not None:
            shape = DoorShape(row.door_size, row.orientation, tuple(row.pattern_ids))
        else:
            shape = ExtenderShape(
                row.extender_length, row.orientation, tuple(row.pattern_ids), tuple(row.pattern_names)
            )
        values = tuple((tag_id, operator, value) for tag_id, operator, value in row.restriction_values)
        return CategoryIdentity(shape, tuple(row.restriction_ids), values, type_cast(Edition, row.edition))

    @property
    def flippable(self) -> bool:
        return self.orientation in FLIPPABLE_ORIENTATIONS

    @classmethod
    def has_tag(cls, tag_id: int | SQLColumnExpression[int]) -> ColumnElement[bool]:
        """Whether the category has `tag_id` as a type (pattern) or a restriction."""
        tag = literal(tag_id, BigInteger) if isinstance(tag_id, int) else tag_id
        return or_(tag == any_(cls.pattern_ids), tag == any_(cls.restriction_ids))

    @classmethod
    def only_tags(cls, tag_ids: Sequence[int]) -> ColumnElement[bool]:
        """Whether every type and restriction of the category is one of `tag_ids`.

        Legacy extender types are names, not IDs, so they never match.
        """
        allowed = literal(list(tag_ids), ARRAY(BigInteger))
        return and_(
            cls.pattern_ids.contained_by(allowed),
            cls.restriction_ids.contained_by(allowed),
            func.cardinality(cls.pattern_names) == 0,
        )


class Record(Base, kw_only=True):
    """One criterion and category shared by an edition's release timelines."""

    __tablename__ = "records"
    __table_args__ = (UniqueConstraint("category_id", "criterion", name="records_identity"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    """Records that existed before releases were merged keep their all-time record's ID."""
    # These repeat the category's, so record queries can filter without joining it.
    build_kind: Mapped[str] = mapped_column(Text)
    edition: Mapped[str] = mapped_column(Text)
    category_id: Mapped[int] = mapped_column(ForeignKey("record_categories.id", ondelete="RESTRICT"))
    category: Mapped[RecordCategory] = relationship(lazy="raise_on_sql", init=False, repr=False)
    criterion: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[bytes] = mapped_column(LargeBinary)
    """A digest of the record's periods, empty while it has none."""
    input_generation: Mapped[int | None] = mapped_column(
        BigInteger,
        default=None,
        comment="The input generation that last published the record's category; older batches leave it alone.",
    )


class TimelineOutcome(Base, kw_only=True):
    """One distinct record result shared across periods and releases."""

    __tablename__ = "record_timeline_outcomes"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    digest: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)


class TimelineOutcomeBuild(Base, kw_only=True):
    """A build that holds or ties an outcome, so a build's results can be found."""

    __tablename__ = "record_timeline_outcome_builds"
    __table_args__ = (Index("record_timeline_outcome_builds_build_idx", "build_id"),)

    outcome_id: Mapped[int] = mapped_column(
        ForeignKey("record_timeline_outcomes.id", ondelete="CASCADE"), primary_key=True
    )
    # No foreign key to builds: archived outcomes outlive deleted builds.
    build_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tied: Mapped[bool] = mapped_column(Boolean)
    """Whether the build ties the holders rather than holding."""


class TimelineHeadline(Base, kw_only=True):
    """A record a build holds now without holding a broader one, in some scope.

    `replace_release_timelines` keeps these in step with current outcomes.
    """

    __tablename__ = "record_headlines"
    __table_args__ = ({"comment": "Records a build holds now without holding a broader one, in some scope."},)

    # No foreign key to builds, as for outcome builds.
    build_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("records.id", ondelete="CASCADE"), primary_key=True, index=True)


class TimelinePeriod(Base, kw_only=True):
    """An outcome during a holder period for a set of exact version IDs."""

    __tablename__ = "record_timeline_periods"
    __table_args__ = (
        Index("record_timeline_periods_outcome_idx", "outcome_id"),
        ExcludeConstraint(
            ("record_id", "="), ("releases", "&&"), ("held_during", "&&"), name="record_timeline_periods_no_overlap"
        ),
        ExcludeConstraint(
            ("record_id", "="),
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
    record_id: Mapped[int] = mapped_column(ForeignKey("records.id", ondelete="CASCADE"))
    outcome_id: Mapped[int] = mapped_column(ForeignKey("record_timeline_outcomes.id"))
    held_during: Mapped[Range[datetime]] = mapped_column(TSTZRANGE)
    releases: Mapped[list[Range[int]] | None] = mapped_column(INT4MULTIRANGE)


class TimelineCurrent(Base, kw_only=True):
    """Current outcomes include builds whose completion date is unknown."""

    __tablename__ = "record_timeline_current"
    __table_args__ = (
        Index("record_timeline_current_outcome_idx", "outcome_id"),
        Index("record_timeline_current_category_idx", "category_id"),
        ExcludeConstraint(("record_id", "="), ("releases", "&&"), name="record_timeline_current_no_overlap"),
        Index(
            "record_timeline_current_all_time_key",
            "record_id",
            unique=True,
            postgresql_where=text("releases IS NULL"),
        ),
        CheckConstraint("NOT isempty(releases)", name="record_timeline_current_releases"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    record_id: Mapped[int] = mapped_column(ForeignKey("records.id", ondelete="CASCADE"))
    # These repeat the record's, so listings filter current rows without joining every record.
    category_id: Mapped[int] = mapped_column(ForeignKey("record_categories.id", ondelete="RESTRICT"))
    criterion: Mapped[str] = mapped_column(Text)
    outcome_id: Mapped[int] = mapped_column(ForeignKey("record_timeline_outcomes.id"))
    releases: Mapped[list[Range[int]] | None] = mapped_column(INT4MULTIRANGE)


class TimelinePublication(Base, kw_only=True):
    """A snapshot of the releases and outcomes shown for a record."""

    __tablename__ = "record_timeline_publications"
    __table_args__ = (
        Index("record_timeline_publications_record_time_idx", "record_id", "published_at", "id"),
        # Recent holder changes walk these newest first.
        Index(
            "record_timeline_publications_gains_idx",
            "published_at",
            postgresql_where=text("gains_holder"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    record_id: Mapped[int] = mapped_column(ForeignKey("records.id", ondelete="RESTRICT"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("record_computation_runs.id", ondelete="RESTRICT"))
    published_at: Mapped[Instant] = mapped_column(InstantUTC())
    # Some scope gained a holder. A new release republishes every record without changing
    # holders, so recent changes cannot afford to compare every publication.
    gains_holder: Mapped[bool] = mapped_column(Boolean, server_default=false())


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
