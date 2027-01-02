"""Stored builds and their category-specific details.

Build holds common fields, moderation status, and relationships such as creators,
media, and tags. Entrance stores opening dimensions and timings for both entrances
and doors. Door adds orientation, and what makes it expandable or tileable.
"""

import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import suppress
from copy import deepcopy
from dataclasses import asdict, field, fields
from decimal import Decimal
from typing import Any, Final, Literal, Self, cast, get_args, override

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ColumnElement,
    Computed,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    SQLColumnExpression,
    Text,
    UniqueConstraint,
    case,
    desc,
    func,
    select,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from whenever import Instant

from squid.config import EMBEDDING_DIMENSION
from squid.core.builds.domain import (
    BuildStatus,
    EditAccess,
    Info,
    MediaTypeLiteral,
    StoredDoorOrientation,
    UnresolvedTags,
)
from squid.core.builds.domain.catalogues import ExternalCatalogue
from squid.core.builds.domain.compatibility import CompatibilityChoice, VersionCompatibility, VersionResultStatus
from squid.core.builds.domain.completion import CompletionDate
from squid.core.builds.domain.credits import (
    Credit,
    CreditAttribution,
    CreditKind,
    CreditRole,
    creator_names,
    name_credits,
    read_creditee,
)
from squid.core.builds.domain.door_form import (
    DoorForm,
    DoorFormKind,
    ExpandableDoor,
    FixedDoor,
    MultiSizeDoor,
    TileableDoor,
)
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.measurements import BuildSize, DoorMeasurements, EntranceSpec
from squid.core.builds.domain.models import BuildKind, PublicBuildPreview, freeze_fields, frozen_field
from squid.core.builds.domain.spec import BuildSpec, DoorSpec, ExtenderSpec, FlyingMachineSpec, MediaLink
from squid.core.builds.domain.tags import (
    RESTRICTION_FIELD_BY_TYPE,
    RESTRICTION_FIELDS,
    RestrictionField,
    UnresolvedTagKind,
    normalize_tag_name,
)
from squid.core.builds.domain.timing import (
    ENTRANCE_MOVEMENTS,
    ENTRANCE_TIMINGS,
    EXTENDER_TIMINGS,
    TIMING_FIELDS,
    TimingConvention,
)
from squid.core.builds.domain.version_spec import EditionSpec, VersionSpec
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.persistence_types import MultiSizeDoorJSON
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import InvalidStateError, JSONValue
from squid.core.i18n import tr
from squid.core.media.models import BuildImageMirror
from squid.core.messages.domain import MessageRef
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC, IntEnumSmallInt, StrEnumText
from squid.core.schematics.domain.flight import MovementMode
from squid.core.sponsors import PublicSponsor
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.models import TagAssignment
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import ReleaseCatalogue, ReleaseRange
from squid.core.versions.errors import InvalidVersionError

_SEQUENCE_SPEC_FIELDS = ("patterns", "credits", *RESTRICTION_FIELDS)
_SIZE_FIELDS = tuple(item.name for item in fields(BuildSize))
_SPECIAL_SPEC_FIELDS = {"category", "version_spec", "unresolved", "links", "details", *_SIZE_FIELDS}
_DIRECT_SPEC_FIELDS = tuple(
    item.name
    for item in fields(BuildSpec)
    if item.name not in _SEQUENCE_SPEC_FIELDS and item.name not in _SPECIAL_SPEC_FIELDS
)


@freeze_fields
class Build(Base, kw_only=True):
    """A build submitted by a user."""

    __tablename__ = "builds"
    __table_args__ = (
        Index("builds_submitter_idx", "submitter_account_id"),
        Index("builds_predecessor_idx", "predecessor_id", postgresql_where=text("predecessor_id IS NOT NULL")),
        CheckConstraint("submission_status = ANY (ARRAY[0, 1, 2])", name="check_status"),
        CheckConstraint(
            "(locked_at IS NULL AND lock_token IS NULL AND lock_expires_at IS NULL) OR "
            "(locked_at IS NOT NULL AND lock_token IS NOT NULL AND lock_expires_at IS NOT NULL)",
            name="builds_lock_lease_complete",
        ),
        CheckConstraint(
            "category IN ('door','extender','utility','flying_machine','entrance','other')",
            name="builds_category_check",
        ),
        CheckConstraint("revision > 0", name="builds_revision_positive"),
        CheckConstraint("reported_volume > 0", name="builds_reported_volume_positive"),
        CheckConstraint("timing_convention IN ('oldest', 'mid', 'newest')", name="builds_timing_convention_check"),
        CheckConstraint(
            "NOT reported_volume_approximate OR reported_volume IS NOT NULL", name="builds_reported_volume_precision"
        ),
        CheckConstraint(
            "NOT dimensions_approximate OR coalesce(width, height, depth) IS NOT NULL",
            name="builds_dimensions_precision",
        ),
        CheckConstraint("depth > 0", name="submissions_build_depth_check"),
        CheckConstraint("height > 0", name="submissions_build_height_check"),
        CheckConstraint("width > 0", name="submissions_build_width_check"),
        CheckConstraint(
            "display_name IS NULL OR (display_name = btrim(display_name) AND display_name <> '' "
            "AND char_length(display_name) <= 120)",
            name="builds_display_name_valid",
        ),
        CheckConstraint(
            "sponsor_installation_id IS NOT NULL OR "
            "(sponsor_display_name IS NULL AND sponsor_address IS NULL AND sponsor_description IS NULL "
            "AND sponsor_website_url IS NULL)",
            name="builds_sponsor_projection_complete",
        ),
        CheckConstraint(
            "sponsor_display_name IS NULL OR char_length(sponsor_display_name) BETWEEN 1 AND 80",
            name="builds_sponsor_display_name_length",
        ),
        CheckConstraint(
            "sponsor_address IS NULL OR char_length(sponsor_address) BETWEEN 1 AND 255",
            name="builds_sponsor_address_length",
        ),
        CheckConstraint(
            "sponsor_description IS NULL OR char_length(sponsor_description) BETWEEN 1 AND 500",
            name="builds_sponsor_description_length",
        ),
        CheckConstraint(
            "sponsor_website_url IS NULL OR "
            "(char_length(sponsor_website_url) BETWEEN 1 AND 2048 AND sponsor_website_url ~ '^https?://')",
            name="builds_sponsor_website_valid",
        ),
        UniqueConstraint("source_submission_draft_id", name="builds_source_submission_draft_id_key"),
        Index("idx_builds_category", "category"),
        Index("idx_builds_submission_time", desc("submission_time")),
        Index(
            "builds_embedding_hnsw_idx",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_where=text("embedding IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=None)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"), default=1)
    """Optimistic version checked by explicit repository writes."""
    submission_status: Mapped[BuildStatus | None] = mapped_column(
        IntEnumSmallInt(BuildStatus), nullable=False, default=None
    )
    width: Mapped[int | None] = mapped_column(Integer, default=None)
    """Declared width in blocks; None means unknown."""
    height: Mapped[int | None] = mapped_column(Integer, default=None)
    depth: Mapped[int | None] = mapped_column(Integer, default=None)
    dimensions_approximate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    reported_volume: Mapped[int | None] = mapped_column(BigInteger, default=None)
    reported_volume_approximate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    completion_time: Mapped[str | None] = mapped_column(Text, default=None)
    """Completion date as supplied by the submitter, including partial dates."""
    completion_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    completion_evidence: Mapped[str | None] = mapped_column(Text, default=None)
    description: Mapped[str | None] = mapped_column(Text, default=None)
    display_name: Mapped[str | None] = mapped_column(Text, default=None)
    server_address: Mapped[str | None] = mapped_column(Text, default=None)
    """Minecraft server where players can visit the build."""
    server_coordinates: Mapped[str | None] = mapped_column(Text, default=None)
    server_command: Mapped[str | None] = mapped_column(Text, default=None)
    """Command that takes a player to the build on that server."""
    predecessor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("builds.id"), default=None)
    iteration_note: Mapped[str | None] = mapped_column(Text, default=None)
    retained_media_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(UUID(as_uuid=True)), default=None)
    source_submission_draft_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    """Stable finalization key retained even if the short-lived source draft is later pruned."""
    sponsor_installation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None, compare=False)
    """Opaque Paper installation ID snapshotted without a mutable foreign key."""
    sponsor_display_name: Mapped[str | None] = mapped_column(Text, default=None, compare=False)
    sponsor_address: Mapped[str | None] = mapped_column(Text, default=None, compare=False)
    sponsor_description: Mapped[str | None] = mapped_column(Text, default=None, compare=False)
    sponsor_website_url: Mapped[str | None] = mapped_column(Text, default=None, compare=False)
    category: Mapped[BuildKind] = mapped_column(StrEnumText(BuildKind), nullable=False, init=False, compare=False)
    submitter_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="builds_submitter_account_id_fkey", ondelete="RESTRICT"),
        nullable=False,
        default=None,
    )
    version_spec_json: Mapped[dict[str, JSONValue]] = mapped_column(
        "version_spec",
        JSONB,
        nullable=False,
        server_default=text("""'{"java": {}}'::jsonb"""),
        default_factory=lambda: VersionSpec(java=EditionSpec()).to_json(),
    )
    """Builds are for Java unless something says otherwise."""

    @property
    def version_spec(self) -> VersionSpec:
        return VersionSpec.from_json(self.version_spec_json)

    @version_spec.setter
    def version_spec(self, value: VersionSpec) -> None:
        self.version_spec_json = value.to_json()

    unresolved_versions: Mapped[str | None] = mapped_column(Text, default=None)
    timing_convention: Mapped[TimingConvention | None] = mapped_column(StrEnumText(TimingConvention), default=None)
    # Builds load without the vector; read and write it through the build vector index.
    embedding: Mapped[list[float] | None] = mapped_column(
        VECTOR(EMBEDDING_DIMENSION), default=None, compare=False, deferred_raiseload=True
    )
    """Application-owned semantic vector stored in the authoritative build row."""
    locked_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None, compare=False)
    lock_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None, compare=False)
    lock_expires_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None, compare=False)
    record_eligible: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    ai_generated: Mapped[bool | None] = mapped_column(Boolean, nullable=False, default=False)
    extra_info: Mapped[Info] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"), default_factory=dict
    )
    submission_time: Mapped[Instant | None] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default=None
    )
    edited_time: Mapped[Instant | None] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default=None
    )

    # PostgreSQL deletes related rows through ON DELETE CASCADE. passive_deletes
    # avoids loading unloaded collections just to delete them. delete-orphan still
    # removes items dropped from a collection while the parent remains.
    build_credits: Mapped[list[BuildCredit]] = relationship(
        back_populates="build",
        default_factory=list,
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
        compare=False,
    )
    build_versions: Mapped[list[BuildVersion]] = relationship(
        back_populates="build",
        default_factory=list,
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
        compare=False,
    )
    compatible_versions: Mapped[list[BuildCompatibleVersion]] = relationship(
        foreign_keys="BuildCompatibleVersion.build_id",
        default_factory=list,
        lazy="raise_on_sql",
        viewonly=True,
        compare=False,
    )
    tags: Mapped[list[TagAssignment]] = relationship(
        default_factory=list,
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    unresolved_tags: Mapped[list[BuildUnresolvedTag]] = relationship(
        order_by=lambda: BuildUnresolvedTag.position,
        default_factory=list,
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    """The rows behind `unresolved`."""

    links: Mapped[list[BuildLink]] = relationship(  # type: ignore[bad-override]
        # SQLAlchemy exposes the same list as the media mixin through a descriptor.
        back_populates="build",
        order_by=lambda: BuildLink.url,
        default_factory=list,
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    catalogue_entries: Mapped[list[BuildCatalogueEntry]] = relationship(
        order_by=lambda: BuildCatalogueEntry.catalogue,
        default_factory=list,
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __mapper_args__ = {
        "polymorphic_on": category,
        "version_id_col": revision,
    }

    versions: list[str] = field(default_factory=list)
    """The releases `version_spec` selects. Saving works them out again."""

    effective_version_names: list[str] | None = field(default=None, repr=False, compare=False)
    compatibility_evidence: tuple[VersionCompatibility, ...] = field(default=(), repr=False, compare=False)
    release_catalogue: ReleaseCatalogue = field(default_factory=ReleaseCatalogue, repr=False, compare=False)
    """Loaded so the build's releases can be shown as ranges; empty on an unloaded build."""
    compatibility_attestation: CompatibilityChoice | None = field(default=None, repr=False, compare=False)
    patterns: list[str] = field(default_factory=list)
    wiring_placement_restrictions: list[str] = field(default_factory=list)
    animated_restrictions: list[str] = field(default_factory=list)
    component_restrictions: list[str] = field(default_factory=list)
    miscellaneous_restrictions: list[str] = field(default_factory=list)
    credits: list[Credit] = field(default_factory=list)
    retained_preview: PublicBuildPreview | None = field(default=None, init=False, compare=False)
    credited_creator_account_ids: frozenset[int] = field(default_factory=frozenset, init=False, compare=False)
    sponsor: Final[PublicSponsor | None] = frozen_field(default=None)
    """Public sponsor details captured at submission time."""
    submitter_discord_id: int | None = None
    source_messages: Final[tuple[MessageRef, ...]] = frozen_field(default=())
    """Source messages in submission order. New builds may carry snapshots from their drafts."""

    def __post_init__(self) -> None:
        if type(self) is Build:
            raise InvalidStateError(
                tr(
                    t"builds-build-instantiated-directly = Build cannot be "
                    t"instantiated directly; construct a category subclass or use from_spec."
                )
            )

    @property
    def creators_ign(self) -> list[str]:
        """The creator and designer names, for screens that show credits as plain names."""
        return creator_names(self.credits)

    @creators_ign.setter
    def creators_ign(self, names: Iterable[str]) -> None:  # pyright: ignore[reportPropertyTypeMismatch]
        # Assignment accepts any iterable; reads return a newly materialized list.
        self.credits = name_credits(names, legacy=True)

    @property
    def unresolved(self) -> UnresolvedTags:
        """The tag names on this build that match no approved tag."""
        return UnresolvedTags.from_entries((row.kind, row.restriction_field, row.name) for row in self.unresolved_tags)

    @unresolved.setter
    def unresolved(self, names: UnresolvedTags) -> None:
        if names != self.unresolved:
            self.unresolved_tags = BuildUnresolvedTag.from_names(names)

    @property
    def display_tags(self) -> tuple[TagAssignment, ...]:
        """Assigned tags, omitting redundant broader tiers from public labels."""
        broader = OFFICIAL_TAGS.broader_keys(assignment.definition.stable_key for assignment in self.tags)
        return tuple(assignment for assignment in self.tags if assignment.definition.stable_key not in broader)

    @property
    def restrictions(
        self,
    ) -> dict[
        Literal[
            "wiring_placement_restrictions",
            "animated_restrictions",
            "component_restrictions",
            "miscellaneous_restrictions",
        ],
        Sequence[str] | None,
    ]:
        """The restriction names, keyed by bucket."""
        return {
            "wiring_placement_restrictions": self.wiring_placement_restrictions,
            "animated_restrictions": self.animated_restrictions,
            "component_restrictions": self.component_restrictions,
            "miscellaneous_restrictions": self.miscellaneous_restrictions,
        }

    @property
    def display_restrictions(self) -> dict[str, list[str]]:
        """Restriction labels per bucket, including unresolved names and the most specific tiers."""
        visible = {tag.definition.display_name for tag in self.display_tags}
        hidden = {tag.definition.display_name for tag in self.tags} - visible
        return {
            name: [value for value in values or () if value not in hidden] for name, values in self.restrictions.items()
        }

    def derive_tag_names(self) -> None:
        """Sort the tags and fill the restriction and pattern names from them.

        Loading and saving both use this, so an edit lists a tag only when it changed.
        """
        self.tags.sort(key=lambda tag: tag.listing_key)
        definitions = [tag.definition for tag in self.tags]
        for restriction_type, name in RESTRICTION_FIELD_BY_TYPE.items():
            setattr(
                self, name, [item.display_name for item in definitions if item.restriction_type == restriction_type]
            )
        self.patterns = [item.display_name for item in definitions if item.semantic_kind is TagSemanticKind.PATTERN]

    def urls_of(self, media_type: MediaTypeLiteral) -> tuple[str, ...]:
        """The URLs of one media type, in link order."""
        return tuple(link.url for link in self.links if link.media_type == media_type)

    def replace_links(self, media_type: MediaTypeLiteral, urls: Iterable[str]) -> None:
        """Replace every link of one media type, preserving the others."""
        kept = [link for link in self.links if link.media_type != media_type]
        self.links[:] = [*kept, *(BuildLink(url=url, media_type=media_type) for url in urls)]

    @property
    def image_urls(self) -> tuple[str, ...]:
        return self.urls_of("image")

    @property
    def video_urls(self) -> tuple[str, ...]:
        return self.urls_of("video")

    @property
    def world_download_urls(self) -> tuple[str, ...]:
        return self.urls_of("world-download")

    @property
    def schematic_urls(self) -> tuple[str, ...]:
        return self.urls_of("schematic")

    @property
    def render_urls(self) -> tuple[str, ...]:
        return self.urls_of("render")

    @property
    def reported_versions(self) -> tuple[str, ...]:
        """Positive compatibility reports independent of the editable declared releases."""
        return tuple(
            item.version for item in self.compatibility_evidence if item.origin in {"attested", "submission_date"}
        )

    @property
    def version_ranges(self) -> tuple[ReleaseRange, ...]:
        """The releases the build works in."""
        working = self.versions if self.effective_version_names is None else self.effective_version_names
        spans = self.release_catalogue.ranges(working)
        # Reaching the newest release doesn't make an explicitly closed range open.
        editions = self.version_spec.editions
        result: list[ReleaseRange] = []
        for span in spans:
            entry = editions.get(span.last.edition)
            if (
                span.through_newest
                and entry
                and any(item.to == span.last.number for item in entry.include)
                and all(item.to is not None for item in entry.include)
            ):
                span = ReleaseRange(span.first, span.last)
            result.append(span)
        return tuple(result)

    def project_releases(self) -> None:
        """Set `effective_version_names` from an unsaved declaration, keeping results already reported.

        A declaration naming a release outside the catalogue leaves the names unknown.
        """
        self.effective_version_names = None
        with suppress(InvalidVersionError):
            self.effective_version_names = self.version_spec.working_releases(
                self.release_catalogue, self.compatibility_evidence
            )

    @property
    def original_link(self) -> str | None:
        """Return the link to the first source message posted in a server, or None.

        Source order prefers the initial submission over follow-up messages. DMs have no
        shareable link, so they are skipped.
        """
        for message in self.source_messages:
            if (link := message.link) is not None:
                return link
        return None

    @property
    def dimensions(self) -> tuple[int | None, int | None, int | None]:
        """Width, height, and depth in blocks; None means that dimension is unknown."""
        return self.width, self.height, self.depth

    @dimensions.setter
    def dimensions(self, dimensions: tuple[int | None, int | None, int | None]) -> None:
        self.width, self.height, self.depth = dimensions

    @property
    def pictured_size(self) -> BuildSize:
        """The size of the build in the photo and schematic.

        For an expandable or tileable door this is only an example. Match on `Door.form` to compare doors.
        """
        return BuildSize(**{name: getattr(self, name) for name in _SIZE_FIELDS})

    @property
    def lacks_size(self) -> bool:
        """Whether nobody has said how large the build is."""
        return self.pictured_size.volume[0] is None

    @classmethod
    def lacks_size_expression(cls) -> ColumnElement[bool]:
        scaling = (
            select(Door.scaling)
            .select_from(Door.__table__)
            .where(Door.build_id == cls.id)
            .correlate(cls)
            .scalar_subquery()
        )
        return cls.catalogue_volume_order().is_(None) & case(
            (
                scaling["kind"].astext == DoorFormKind.EXPANDABLE,
                func.coalesce(func.jsonb_array_length(scaling["formulas"]["branches"]), 0) == 0,
            ),
            (scaling["kind"].astext == DoorFormKind.TILEABLE, scaling["tile"].astext.is_(None)),
            else_=true(),
        )

    @classmethod
    def catalogue_volume_order(cls) -> ColumnElement[int]:
        calculated = cls.width.cast(BigInteger) * cls.height * cls.depth
        return case(
            (
                cls.dimensions_approximate & ~cls.reported_volume_approximate,
                func.coalesce(cls.reported_volume, calculated),
            ),
            else_=func.coalesce(calculated, cls.reported_volume),
        )

    @classmethod
    def newest_timing_expression(cls, ticks: SQLColumnExpression[int | None]) -> ColumnElement[int | None]:
        return ticks + case(
            {convention: TimingConvention.NEWEST.offset - convention.offset for convention in TimingConvention},
            value=cls.timing_convention,
            else_=0,
        )

    def timings(self, *, newest: bool = False) -> Iterator[tuple[str, int, bool]]:
        """Yield each timing of the pictured build: its public field, game ticks and approximation flag.

        Only entrance movement changes with the timing convention. Reset times
        and extender timings always use the reported value.
        """
        if isinstance(self, Entrance):
            pictured = self.pictured
            for name in ENTRANCE_TIMINGS:
                ticks = getattr(pictured, name)
                if newest and name in ENTRANCE_MOVEMENTS:
                    ticks = TimingConvention.convert_ticks(ticks, self.timing_convention)
                if ticks is not None:
                    yield TIMING_FIELDS[name], ticks, getattr(pictured, f"{name}_approximate")
        elif isinstance(self, Extender):
            for name in EXTENDER_TIMINGS:
                if (ticks := getattr(self, name)) is not None:
                    yield TIMING_FIELDS[name], ticks, getattr(self, f"{name}_approximate")

    @property
    def catalogue_name(self) -> CatalogueName:
        from squid.core.builds.domain.titles import format_build_category

        formatted = format_build_category(self)
        baseline = display_baseline.get()
        if baseline is None:
            return formatted.render()
        return baseline.render(formatted, kind=self.category.value)

    def edit_values(self) -> dict[str, Any]:
        """Return comparable fields, replacing related objects with their display data."""
        values = {item.name: getattr(self, item.name) for item in fields(self) if item.compare}
        values["credits"] = [credit.to_json() for credit in self.credits]
        values["creators_ign"] = self.creators_ign
        values["links"] = [{"url": link.url, "media_type": link.media_type} for link in self.links]
        values["catalogue_entries"] = [(entry.catalogue, entry.entry_id) for entry in self.catalogue_entries]
        values["tags"] = [
            {
                "tag_id": tag.definition.id,
                "value": tag.value,
                "display_unit": tag.display_unit,
                "display_order": tag.display_order,
                "evidence": tag.evidence,
                "origin": tag.origin,
            }
            for tag in self.tags
        ]
        values["source_messages"] = [asdict(message) for message in self.source_messages]
        values["sponsor"] = None if self.sponsor is None else asdict(self.sponsor)
        return values

    @property
    def maintainer_account_ids(self) -> frozenset[int]:
        """The submitter and accounts linked to `creator` credits; other credit roles are attribution only."""
        if self.submitter_account_id is None:
            return self.credited_creator_account_ids
        return self.credited_creator_account_ids | {self.submitter_account_id}

    def is_maintainer(self, account_id: int | None) -> bool:
        return account_id in self.maintainer_account_ids

    def edit_access(self, account_id: int | None, *, may_edit_any: bool) -> EditAccess:
        return EditAccess.of(self.maintainer_account_ids, account_id, may_edit_any=may_edit_any)

    @staticmethod
    def from_spec(
        spec: BuildSpec,
        *,
        sponsor: PublicSponsor | None = None,
        tags: Iterable[TagAssignment] = (),
        extra_info: Info | None = None,
    ) -> Build:
        """Create an unsaved build of the spec's category.

        `tags` are assignments the caller has already resolved, so an unsaved build can show
        its title; saving resolves the names again.

        Raises:
            InvalidBuildError: If the spec has no category.
        """
        if spec.category is None:
            msg = "A build cannot be created before its category is known."
            raise InvalidBuildError(msg, context={"category": None})
        build = BUILD_CLASS_BY_CATEGORY[spec.category](sponsor=sponsor)
        build.tags = list(tags)
        build.extra_info = cast(Info, dict(extra_info or {}))
        build.apply_spec(spec)
        return build

    def spec(self) -> BuildSpec:
        """The build's editable fields. Links are grouped by media type."""
        values: dict[str, Any] = {name: getattr(self, name) for name in _DIRECT_SPEC_FIELDS}
        size = self.pictured_size
        values.update((name, getattr(size, name)) for name in _SIZE_FIELDS)
        values.update((name, tuple(getattr(self, name) or ())) for name in _SEQUENCE_SPEC_FIELDS)
        return BuildSpec(
            category=self.category,
            version_spec=self.version_spec,
            unresolved=self.unresolved,
            links=tuple(
                MediaLink(link.url, media_type)
                for media_type in get_args(MediaTypeLiteral)
                for link in self.links
                if link.media_type == media_type
            ),
            details=self._details_spec(),
            **values,
        )

    def apply_spec(self, spec: BuildSpec) -> None:
        """Write `spec` onto this build, leaving the fields that already match untouched.

        Untouched links keep their rows. Showcase tags are not part of a spec, and
        saving resolves the restriction and pattern names into tags again.

        Raises:
            InvalidBuildError: If the spec is for another category. Change the category first.
        """
        if spec.category is not self.category:
            msg = "The spec is for another category than the build."
            raise InvalidBuildError(msg, context={"category": spec.category, "build_category": self.category})
        current = self.spec()
        if spec.completion_time != current.completion_time:
            # Saving falls back to the submission time when nothing gives a date.
            known = CompletionDate.parse(spec.completion_time)
            self.completion_at = known.latest() if known is not None else None
        for name in _DIRECT_SPEC_FIELDS:
            if getattr(spec, name) != getattr(current, name):
                setattr(self, name, getattr(spec, name))
        if spec.version_spec is not None and spec.version_spec != current.version_spec:
            self.version_spec = spec.version_spec
        for name in _SEQUENCE_SPEC_FIELDS:
            if getattr(spec, name) != getattr(current, name):
                setattr(self, name, list(getattr(spec, name)))
        self.unresolved = spec.unresolved
        for media_type in get_args(MediaTypeLiteral):
            urls = [link.url for link in spec.links if link.media_type == media_type]
            if urls != [link.url for link in current.links if link.media_type == media_type]:
                self.replace_links(media_type, urls)
        self._apply_measurements(spec)

    def _details_spec(self) -> EntranceSpec | ExtenderSpec | FlyingMachineSpec | None:
        return None

    def _apply_measurements(self, spec: BuildSpec) -> None:
        """Write the size and the category's own details."""
        for name in _SIZE_FIELDS:
            setattr(self, name, getattr(spec, name))

    def copy_for_edit(self, *, source_messages: tuple[MessageRef, ...] | None = None) -> Build:
        """Create an unsaved copy for previewing edits, without ORM history.

        Most values are deep-copied. Links, catalogue entries, unresolved names and tag assignments are rebuilt, but
        assignments retain the original tag definitions.
        """
        values = {
            item.name: deepcopy(getattr(self, item.name))
            for item in fields(self)
            if item.init and item.compare and item.name not in {"links", "catalogue_entries", "tags", "unresolved_tags"}
        }
        values["unresolved_tags"] = BuildUnresolvedTag.from_names(self.unresolved)
        values["links"] = [BuildLink(url=link.url, media_type=link.media_type) for link in self.links]
        values["catalogue_entries"] = [
            BuildCatalogueEntry(entry.catalogue, entry.entry_id) for entry in self.catalogue_entries
        ]
        values["tags"] = [
            TagAssignment(tag.definition, tag.value, tag.display_unit, tag.display_order, tag.evidence, tag.origin)
            for tag in self.tags
        ]
        for original, copied in zip(self.tags, values["tags"], strict=True):
            copied.display_unit_definition = original.display_unit_definition
            copied.created_at = original.created_at
            copied.created_by_account_id = original.created_by_account_id
            copied.definition_revision = original.definition_revision
            copied.inherited_from = original.inherited_from
            copied.build_id = original.build_id
        if source_messages is not None:
            values["source_messages"] = source_messages
        copied = type(self)(**values)
        copied.credited_creator_account_ids = self.credited_creator_account_ids
        copied.compatibility_attestation = self.compatibility_attestation
        copied.release_catalogue = self.release_catalogue
        copied.compatibility_evidence = self.compatibility_evidence
        copied.effective_version_names = self.effective_version_names
        return copied

    def recategorized(self, category: BuildKind) -> Build:
        """Create an unsaved copy in another category, keeping the facts both categories share."""
        original = self.copy_for_edit()
        shared = {item.name for item in fields(Build) if item.init and item.compare} - {"category"}
        copied = BUILD_CLASS_BY_CATEGORY[category](**{name: getattr(original, name) for name in shared})
        copied.credited_creator_account_ids = self.credited_creator_account_ids
        copied.compatibility_attestation = self.compatibility_attestation
        copied.release_catalogue = self.release_catalogue
        copied.compatibility_evidence = self.compatibility_evidence
        copied.effective_version_names = self.effective_version_names
        copied.apply_spec(self.spec().with_category(category))
        return copied

    def diff[T: Any](self, other: Build, *, allow_different_id: bool = False) -> list[tuple[str, T, T]]:
        """Return changed fields as (name, old value, new value) tuples.

        Compare builds of the same category. Media changes are grouped by URL type.
        IDs are checked but are not reported as changes.

        Raises:
            InvalidBuildError: If categories differ, or IDs differ without
                allow_different_id=True.
        """
        if type(self) is not type(other):
            msg = "Cannot diff builds of different categories."
            raise InvalidBuildError(msg, context={"left": type(self).__name__, "right": type(other).__name__})
        if self.id != other.id and not allow_different_id:
            msg = "The IDs of the builds are different."
            raise InvalidBuildError(msg, context={"left_id": self.id, "right_id": other.id})

        differences: list[tuple[str, T, T]] = []
        mine = self.edit_values()
        theirs = other.edit_values()
        for name, value in mine.items():
            if name in {"id", "links"}:
                continue
            if value != theirs[name]:
                differences.append((name, value, theirs[name]))
        for media_type in get_args(MediaTypeLiteral):
            mine = list(self.urls_of(media_type))
            theirs = list(other.urls_of(media_type))
            if mine != theirs:
                differences.append((f"{media_type.replace('-', '_')}_urls", cast(T, mine), cast(T, theirs)))
        return differences


class Entrance(Build, kw_only=True):
    """An entrance build."""

    __tablename__ = "entrances"
    __table_args__ = (
        CheckConstraint(
            "NOT opening_time_approximate OR opening_time IS NOT NULL",
            name="entrances_opening_time_precision",
        ),
        CheckConstraint(
            "NOT closing_time_approximate OR closing_time IS NOT NULL",
            name="entrances_closing_time_precision",
        ),
        CheckConstraint(
            "NOT opening_visible_time_approximate OR opening_visible_time IS NOT NULL",
            name="entrances_opening_visible_time_precision",
        ),
        CheckConstraint(
            "NOT closing_visible_time_approximate OR closing_visible_time IS NOT NULL",
            name="entrances_closing_visible_time_precision",
        ),
        CheckConstraint(
            "NOT opening_reset_time_approximate OR opening_reset_time IS NOT NULL",
            name="entrances_opening_reset_time_precision",
        ),
        CheckConstraint(
            "NOT closing_reset_time_approximate OR closing_reset_time IS NOT NULL",
            name="entrances_closing_reset_time_precision",
        ),
    )
    __mapper_args__ = {
        "polymorphic_load": "selectin",
        "polymorphic_identity": BuildKind.ENTRANCE,
    }

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="entrances_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )

    door_width: Mapped[int | None] = mapped_column(Integer, default=None)
    door_height: Mapped[int | None] = mapped_column(Integer, default=None)
    door_depth: Mapped[int | None] = mapped_column(Integer, default=None)
    # Timings are game ticks; None means the timing has not been supplied.
    normal_opening_time: Mapped[int | None] = mapped_column(
        "opening_time", BigInteger, key="normal_opening_time", default=None
    )
    normal_closing_time: Mapped[int | None] = mapped_column(
        "closing_time", BigInteger, key="normal_closing_time", default=None
    )
    visible_opening_time: Mapped[int | None] = mapped_column(
        "opening_visible_time", BigInteger, key="visible_opening_time", default=None
    )
    visible_closing_time: Mapped[int | None] = mapped_column(
        "closing_visible_time", BigInteger, key="visible_closing_time", default=None
    )

    opening_reset_time: Mapped[int | None] = mapped_column(BigInteger, default=None)
    closing_reset_time: Mapped[int | None] = mapped_column(BigInteger, default=None)
    normal_opening_time_approximate: Mapped[bool] = mapped_column(
        "opening_time_approximate",
        Boolean,
        key="normal_opening_time_approximate",
        default=False,
        server_default=text("false"),
    )
    normal_closing_time_approximate: Mapped[bool] = mapped_column(
        "closing_time_approximate",
        Boolean,
        key="normal_closing_time_approximate",
        default=False,
        server_default=text("false"),
    )
    visible_opening_time_approximate: Mapped[bool] = mapped_column(
        "opening_visible_time_approximate",
        Boolean,
        key="visible_opening_time_approximate",
        default=False,
        server_default=text("false"),
    )
    visible_closing_time_approximate: Mapped[bool] = mapped_column(
        "closing_visible_time_approximate",
        Boolean,
        key="visible_closing_time_approximate",
        default=False,
        server_default=text("false"),
    )
    opening_reset_time_approximate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    closing_reset_time_approximate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))

    @property
    def pictured(self) -> DoorMeasurements:
        """The opening, size and timings of the entrance in the photo and schematic."""
        return DoorMeasurements(
            **{item.name: getattr(self, item.name) for item in fields(EntranceSpec)}, size=super().pictured_size
        )

    @property
    def door_dimensions(self) -> tuple[int | None, int | None, int | None]:
        """Width, height, and depth in blocks; None means that part is unknown."""
        return self.door_width, self.door_height, self.door_depth

    @override
    def _details_spec(self) -> EntranceSpec:
        return EntranceSpec(
            door_dimensions=self.door_dimensions,
            normal_opening_time=self.normal_opening_time,
            normal_closing_time=self.normal_closing_time,
            visible_opening_time=self.visible_opening_time,
            visible_closing_time=self.visible_closing_time,
            opening_reset_time=self.opening_reset_time,
            closing_reset_time=self.closing_reset_time,
            normal_opening_time_approximate=self.normal_opening_time_approximate,
            normal_closing_time_approximate=self.normal_closing_time_approximate,
            visible_opening_time_approximate=self.visible_opening_time_approximate,
            visible_closing_time_approximate=self.visible_closing_time_approximate,
            opening_reset_time_approximate=self.opening_reset_time_approximate,
            closing_reset_time_approximate=self.closing_reset_time_approximate,
        )

    @override
    def _apply_measurements(self, spec: BuildSpec) -> None:
        super()._apply_measurements(spec)
        details = spec.entrance
        assert details is not None
        self.door_width, self.door_height, self.door_depth = details.door_dimensions
        self.normal_opening_time = details.normal_opening_time
        self.normal_closing_time = details.normal_closing_time
        self.visible_opening_time = details.visible_opening_time
        self.visible_closing_time = details.visible_closing_time
        self.opening_reset_time = details.opening_reset_time
        self.closing_reset_time = details.closing_reset_time
        self.normal_opening_time_approximate = details.normal_opening_time_approximate
        self.normal_closing_time_approximate = details.normal_closing_time_approximate
        self.visible_opening_time_approximate = details.visible_opening_time_approximate
        self.visible_closing_time_approximate = details.visible_closing_time_approximate
        self.opening_reset_time_approximate = details.opening_reset_time_approximate
        self.closing_reset_time_approximate = details.closing_reset_time_approximate


class Door(Entrance, kw_only=True):
    """A door build with specific dimensions and timing information."""

    __tablename__ = "doors"
    __mapper_args__ = {
        "polymorphic_load": "selectin",
        "polymorphic_identity": BuildKind.DOOR,
    }

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("entrances.build_id", name="doors_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )
    __table_args__ = (
        CheckConstraint(
            "scaling IS NULL OR (scaling->'schema_version' = '1'::jsonb "
            "AND scaling->>'kind' IN ('expandable', 'tileable')) IS TRUE",
            name="doors_scaling_check",
        ),
    )

    scaling: Mapped[MultiSizeDoor | None] = mapped_column(
        MultiSizeDoorJSON(),
        default=None,
        comment="How an expandable or tileable door grows, with its example. Its own measurement columns are null.",
    )
    """Set for an expandable or tileable door, whose measurement columns are then empty."""
    orientation: Mapped[StoredDoorOrientation] = mapped_column(Text, default="Door", server_default="Door")

    @property
    def form(self) -> DoorForm:
        return self.scaling or FixedDoor(super().pictured)

    @property
    def formulas(self) -> ExpansionFormulas | None:
        return self.scaling.formulas if isinstance(self.scaling, ExpandableDoor) else None

    @property
    @override
    def pictured(self) -> DoorMeasurements:
        return self.form.pictured

    @property
    @override
    def pictured_size(self) -> BuildSize:
        return self.pictured.size

    @property
    @override
    def lacks_size(self) -> bool:
        match self.scaling:
            case ExpandableDoor(formulas=formulas):
                return formulas is None or not formulas.branches
            case TileableDoor(tile=tile):
                return tile is None
            case None:
                return super().lacks_size

    @override
    def _details_spec(self) -> DoorSpec:
        pictured = self.pictured
        return DoorSpec(
            **{item.name: getattr(pictured, item.name) for item in fields(EntranceSpec)},
            orientation=self.orientation,
            parameterization=self.formulas,
            tile=self.scaling.tile if isinstance(self.scaling, TileableDoor) else None,
        )

    @override
    def _apply_measurements(self, spec: BuildSpec) -> None:
        details = spec.door
        assert details is not None
        # A spec turns the trapdoor type into a restriction before it gets here.
        self.orientation = cast(StoredDoorOrientation, details.orientation)
        kind = spec.door_kind
        if kind is DoorFormKind.FIXED:
            self.scaling = None
            super()._apply_measurements(spec)
            return
        example = DoorMeasurements(
            **{item.name: getattr(details, item.name) for item in fields(EntranceSpec)}, size=spec.pictured_size
        )
        self.scaling = (
            TileableDoor(details.tile, example)
            if kind is DoorFormKind.TILEABLE
            else ExpandableDoor(details.parameterization, example)
        )
        # Nothing may compare the door by its example.
        super()._apply_measurements(BuildSpec(category=BuildKind.DOOR))


class Extender(Build, kw_only=True):
    """An extender build."""

    __tablename__ = "extenders"
    __mapper_args__ = {
        "polymorphic_load": "selectin",
        "polymorphic_identity": BuildKind.EXTENDER,
    }

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="extenders_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )
    orientation: Mapped[str | None] = mapped_column(Text, default=None)
    extension_length: Mapped[int | None] = mapped_column(Integer, default=None)
    extender_type: Mapped[str | None] = mapped_column(Text, default=None)
    # Timings are game ticks; None means the timing has not been supplied.
    extension_time: Mapped[int | None] = mapped_column(BigInteger, default=None)
    retraction_time: Mapped[int | None] = mapped_column(BigInteger, default=None)
    extension_reset_time: Mapped[int | None] = mapped_column(BigInteger, default=None)
    retraction_reset_time: Mapped[int | None] = mapped_column(BigInteger, default=None)
    extension_time_approximate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    retraction_time_approximate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    extension_reset_time_approximate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    retraction_reset_time_approximate: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )

    @override
    def _details_spec(self) -> ExtenderSpec:
        return ExtenderSpec(
            orientation=self.orientation,
            extension_length=self.extension_length,
            extender_type=self.extender_type,
            extension_time=self.extension_time,
            retraction_time=self.retraction_time,
            extension_reset_time=self.extension_reset_time,
            retraction_reset_time=self.retraction_reset_time,
            extension_time_approximate=self.extension_time_approximate,
            retraction_time_approximate=self.retraction_time_approximate,
            extension_reset_time_approximate=self.extension_reset_time_approximate,
            retraction_reset_time_approximate=self.retraction_reset_time_approximate,
        )

    @override
    def _apply_measurements(self, spec: BuildSpec) -> None:
        super()._apply_measurements(spec)
        details = spec.extender
        assert details is not None
        self.orientation = details.orientation
        self.extension_length = details.extension_length
        self.extender_type = details.extender_type
        self.extension_time = details.extension_time
        self.retraction_time = details.retraction_time
        self.extension_reset_time = details.extension_reset_time
        self.retraction_reset_time = details.retraction_reset_time
        self.extension_time_approximate = details.extension_time_approximate
        self.retraction_time_approximate = details.retraction_time_approximate
        self.extension_reset_time_approximate = details.extension_reset_time_approximate
        self.retraction_reset_time_approximate = details.retraction_reset_time_approximate


class Utility(Build, kw_only=True):
    """A utility build."""

    __tablename__ = "utilities"
    __mapper_args__ = {
        "polymorphic_load": "selectin",
        "polymorphic_identity": BuildKind.UTILITY,
    }

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="utilities_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )


class FlyingMachine(Build, kw_only=True):
    """A machine that keeps moving by itself."""

    __tablename__ = "flying_machines"
    __mapper_args__ = {
        "polymorphic_load": "selectin",
        "polymorphic_identity": BuildKind.FLYING_MACHINE,
    }

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="flying_machines_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )
    piston_count: Mapped[int | None] = mapped_column(Integer, default=None, init=False, compare=False)
    """Normal and sticky pistons in the primary schematic. Null when its blocks are not all known."""
    mode_rows: Mapped[list[FlyingMachineMode]] = relationship(
        default_factory=list,
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
        compare=False,
    )

    @property
    def modes(self) -> tuple[MovementMode, ...]:
        """The movements it can repeat, fastest first."""
        return self._details_spec().modes

    @override
    def _details_spec(self) -> FlyingMachineSpec:
        return FlyingMachineSpec(modes=tuple(row.to_mode() for row in self.mode_rows))

    @override
    def _apply_measurements(self, spec: BuildSpec) -> None:
        super()._apply_measurements(spec)
        details = spec.flying_machine
        assert details is not None
        # A movement that stays keeps its row, because records name the row.
        kept = {(mode.displacement, mode.cycle_time): row for row in self.mode_rows for mode in (row.to_mode(),)}
        rows: list[FlyingMachineMode] = []
        for mode in details.modes:
            row = kept.get((mode.displacement, mode.cycle_time)) or FlyingMachineMode.from_mode(mode)
            row.push_limit = mode.push_limit
            row.pinhole_size = mode.pinhole_size
            rows.append(row)
        self.mode_rows[:] = rows

    @override
    def copy_for_edit(self, *, source_messages: tuple[MessageRef, ...] | None = None) -> Build:
        copied = super().copy_for_edit(source_messages=source_messages)
        assert isinstance(copied, FlyingMachine)
        copied.mode_rows = [FlyingMachineMode.from_mode(row.to_mode(), id=row.id) for row in self.mode_rows]
        copied.piston_count = self.piston_count
        return copied

    @override
    def edit_values(self) -> dict[str, Any]:
        return super().edit_values() | {"modes": self._details_spec().to_answer()}


class FlyingMachineMode(Base, kw_only=True):
    """One movement that a flying machine can repeat. Records rank these, so a saved one keeps its ID."""

    __tablename__ = "flying_machine_modes"
    __table_args__ = (
        UniqueConstraint("build_id", "dx", "dy", "dz", "cycle_time", name="flying_machine_modes_movement_key"),
        CheckConstraint("dx <> 0 OR dy <> 0 OR dz <> 0", name="flying_machine_modes_moves"),
        CheckConstraint("cycle_time >= 1 AND cycle_time = trunc(cycle_time)", name="flying_machine_modes_cycle_check"),
        CheckConstraint("push_limit >= 1 AND pinhole_size >= 1", name="flying_machine_modes_facts_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=None, compare=False)
    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("flying_machines.build_id", name="flying_machine_modes_build_id_fkey", ondelete="CASCADE"),
        nullable=False,
        init=False,
        compare=False,
    )
    dx: Mapped[int] = mapped_column(Integer)
    """Blocks moved each cycle, along the axes of the schematic."""
    dy: Mapped[int] = mapped_column(Integer)
    dz: Mapped[int] = mapped_column(Integer)
    cycle_time: Mapped[Decimal] = mapped_column(Numeric)
    """Game ticks between repeats. Some machines need more than a bigint holds."""
    push_limit: Mapped[int | None] = mapped_column(Integer, default=None)
    """The most blocks that one piston moves at once."""
    pinhole_size: Mapped[int | None] = mapped_column(Integer, default=None)
    """How many cells of a wall across its path must be open for the machine to fit through."""
    speed: Mapped[Decimal] = mapped_column(
        Numeric,
        Computed("20.0 * (abs(dx) + abs(dy) + abs(dz)) / cycle_time", persisted=True),
        init=False,
        compare=False,
    )
    """Blocks per second, adding the blocks moved along each axis."""

    @classmethod
    def from_mode(cls, mode: MovementMode, *, id: int | None = None) -> Self:
        x, y, z = mode.displacement
        return cls(
            id=cast(int, id),
            dx=x,
            dy=y,
            dz=z,
            cycle_time=Decimal(mode.cycle_time),
            push_limit=mode.push_limit,
            pinhole_size=mode.pinhole_size,
        )

    def to_mode(self) -> MovementMode:
        return MovementMode((self.dx, self.dy, self.dz), int(self.cycle_time), self.push_limit, self.pinhole_size)


class OtherBuild(Build, kw_only=True):
    """A build which does not fit one of the structured catalogue categories."""

    __tablename__ = "other_builds"
    __mapper_args__ = {
        "polymorphic_load": "selectin",
        "polymorphic_identity": BuildKind.OTHER,
    }

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="other_builds_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )


class BuildCredit(Base):
    """A build contribution and the observed identity used to attribute it."""

    __tablename__ = "build_credits"
    __table_args__ = (
        UniqueConstraint(
            "build_id", "position", name="build_credits_position_key", deferrable=True, initially="DEFERRED"
        ),
        CheckConstraint("creator_source IN ('automatic', 'reviewed')", name="build_credits_creator_source_check"),
        Index("build_credits_alias_idx", "alias_id"),
        Index("build_credits_subject_idx", "kind", "subject"),
        CheckConstraint("position >= 0", name="build_credits_position_nonnegative"),
        CheckConstraint("name = btrim(name) AND char_length(name) BETWEEN 1 AND 255", name="build_credits_name_valid"),
        CheckConstraint(
            "kind IN ('name','discord','minecraft_java','minecraft_bedrock','unknown','common')",
            name="build_credits_kind_valid",
        ),
        CheckConstraint("role IN ('creator','designer','layout','contributor')", name="build_credits_role_valid"),
        CheckConstraint(
            "attribution IN ('explicit','assumed_sender','confirmed','legacy')", name="build_credits_attribution_valid"
        ),
        CheckConstraint(
            "kind <> 'name' OR (subject IS NULL AND username IS NULL)", name="build_credits_generic_reference"
        ),
        CheckConstraint(
            "kind NOT IN ('unknown','common') OR (subject IS NULL AND username IS NULL AND alias_id IS NULL"
            " AND creator_id IS NULL AND proposed_creator_id IS NULL)",
            name="build_credits_no_one_reference",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid(), init=False)
    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="build_credits_build_id_fkey", ondelete="CASCADE"),
        init=False,
        compare=False,
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[CreditKind] = mapped_column(StrEnumText(CreditKind), default=CreditKind.NAME)
    username: Mapped[str | None] = mapped_column(Text, default=None)
    subject: Mapped[str | None] = mapped_column(Text, default=None)
    role: Mapped[CreditRole] = mapped_column(StrEnumText(CreditRole), default=CreditRole.CREATOR)
    display_role: Mapped[str | None] = mapped_column(Text, default=None)
    attribution: Mapped[CreditAttribution] = mapped_column(
        StrEnumText(CreditAttribution), default=CreditAttribution.EXPLICIT
    )
    source_message_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("messages.id", ondelete="RESTRICT"), default=None
    )
    alias_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("creator_aliases.id", name="build_credits_alias_id_fkey", ondelete="RESTRICT"),
        default=None,
    )

    creator_id: Mapped[int | None] = mapped_column(
        ForeignKey("creators.id", ondelete="SET NULL"), default=None, index=True
    )
    """The creator staff gave this credit to. Without one, `credit_creators` matches linked identities."""
    creator_source: Mapped[str] = mapped_column(Text, default="automatic", server_default=text("'automatic'"))
    proposed_creator_id: Mapped[int | None] = mapped_column(
        ForeignKey("creators.id", ondelete="SET NULL"), default=None, index=True
    )

    build: Mapped[Build] = relationship(back_populates="build_credits", lazy="raise_on_sql", repr=False, default=None)

    def to_credit(self) -> Credit:
        return Credit(
            credit_id=self.id,
            name_id=self.alias_id,
            who=read_creditee(self.kind, self.name, username=self.username, subject=self.subject),
            role=self.role,
            display_role=self.display_role,
            attribution=self.attribution,
            source_message_id=self.source_message_id,
        )


# BuildLoader joins these links to messages in one batch query. A separate
# relationship on Build would duplicate that loading.
class BuildSourceMessage(Base):
    """Association table between builds and the Discord messages they came from.

    Many-to-many in both directions: one submission can span a body message plus
    follow-up images, and one build-log message can yield several builds at once.
    The message side is RESTRICT because a message row is a retained fact that
    outlives the builds referring to it; deleting a build only drops the link.
    """

    __tablename__ = "build_source_messages"
    __table_args__ = (Index("build_source_messages_message_id_idx", "message_id"),)

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="build_source_messages_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        compare=False,
    )
    message_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("messages.id", name="build_source_messages_message_id_fkey", ondelete="RESTRICT"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    """Submission order, so the first message stays identifiable as the request itself."""


class BuildVersion(Base):
    """Association table between builds and their versions."""

    __tablename__ = "build_versions"
    __table_args__ = (Index("build_versions_version_idx", "version_id"),)
    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="build_versions_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )
    version_id: Mapped[int] = mapped_column(
        SmallInteger,
        ForeignKey("versions.id", name="build_versions_version_id_fkey", ondelete="RESTRICT"),
        primary_key=True,
    )

    build: Mapped[Build] = relationship(back_populates="build_versions", lazy="raise_on_sql", repr=False, default=None)


class BuildVersionReport(Base, kw_only=True):
    __tablename__ = "build_version_reports"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('attested', 'incompatible', 'submission_date')", name="build_version_reports_outcome_check"
        ),
        CheckConstraint("NOT server_only OR server_key IS NOT NULL", name="build_version_reports_server_scope"),
        CheckConstraint("status IN ('pending', 'confirmed', 'rejected')", name="build_version_reports_status_check"),
        Index("build_version_reports_build_version_idx", "build_id", "version_id", desc("id")),
        # A member changes their unconfirmed result instead of piling up reports.
        Index(
            "build_version_reports_pending_key",
            "build_id",
            "version_id",
            "account_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    build_id: Mapped[int] = mapped_column(ForeignKey("builds.id", ondelete="CASCADE"))
    version_id: Mapped[int] = mapped_column(ForeignKey("versions.id", ondelete="RESTRICT"))
    outcome: Mapped[str] = mapped_column(Text)
    reported_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)
    account_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("accounts.id", ondelete="SET NULL"), default=None
    )
    server_key: Mapped[str | None] = mapped_column(Text, default=None)
    server_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    status: Mapped[VersionResultStatus] = mapped_column(
        StrEnumText(VersionResultStatus),
        default=VersionResultStatus.CONFIRMED,
        server_default=VersionResultStatus.CONFIRMED.value,
    )
    """Only confirmed reports decide which releases the build works in."""
    settlement_id: Mapped[uuid.UUID | None] = mapped_column(UUID, default=None)
    settled_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    settlement: Mapped[str | None] = mapped_column(Text, default=None)
    reviewer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("accounts.id", ondelete="SET NULL"), default=None
    )
    """Who confirmed or rejected a member's report."""


class BuildCompatibleVersion(Base):
    __tablename__ = "build_compatible_versions"
    __table_args__ = (Index("build_compatible_versions_version_idx", "version_id"),)

    build_id: Mapped[int] = mapped_column(ForeignKey("builds.id", ondelete="CASCADE"), primary_key=True, init=False)
    version_id: Mapped[int] = mapped_column(ForeignKey("versions.id", ondelete="CASCADE"), primary_key=True)
    basis_version_id: Mapped[int] = mapped_column(ForeignKey("versions.id", ondelete="CASCADE"))
    origin: Mapped[str] = mapped_column(Text)
    report_id: Mapped[int | None] = mapped_column(
        ForeignKey("build_version_reports.id", ondelete="CASCADE"), default=None
    )


@Base.registry.mapped
class _LinkMirror:
    """URL projection for rendering links without fetching the stored images."""

    __table__ = BuildImageMirror.__table__
    __mapper_args__ = {
        "include_properties": (
            "id",
            "build_id",
            "url",
            "video_url",
            "video_title",
            "public_url",
            "thumbnail_url",
            "medium_url",
        )
    }
    video_url: Mapped[str | None]
    video_title: Mapped[str | None]
    public_url: Mapped[str | None]
    thumbnail_url: Mapped[str | None]
    medium_url: Mapped[str | None]


class BuildUnresolvedTag(Base):
    """A tag name on a build that matches no approved tag."""

    __tablename__ = "build_unresolved_tags"
    __table_args__ = (
        CheckConstraint("kind IN ('restriction', 'pattern', 'showcase')", name="build_unresolved_tags_kind_check"),
        CheckConstraint(
            "(kind = 'restriction') = (restriction_field IS NOT NULL)", name="build_unresolved_tags_field_check"
        ),
        CheckConstraint("btrim(name) <> ''", name="build_unresolved_tags_name_check"),
        Index("build_unresolved_tags_name_idx", "kind", "normalized_name"),
    )

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="build_unresolved_tags_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )
    kind: Mapped[UnresolvedTagKind] = mapped_column(Text, primary_key=True)
    normalized_name: Mapped[str] = mapped_column(Text, primary_key=True)
    """The name as `normalize_tag_name` returns it; a build holds each one once per kind."""
    name: Mapped[str] = mapped_column(Text)
    """The name as it was typed."""
    restriction_field: Mapped[RestrictionField | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(SmallInteger)

    @classmethod
    def from_names(cls, names: UnresolvedTags) -> list[BuildUnresolvedTag]:
        # Adding the names to an empty set drops the repeats that the primary key would refuse.
        unique = UnresolvedTags().add(restrictions=names.restrictions, patterns=names.patterns, showcase=names.showcase)
        return [
            cls(kind, normalize_tag_name(name), name.strip(), field_name, position)
            for position, (kind, field_name, name) in enumerate(unique.entries())
        ]


class BuildLink(Base):
    """A URL associated with a build, such as an image, schematic, or world download."""

    __tablename__ = "build_links"
    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="build_links_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )
    url: Mapped[str] = mapped_column(Text, nullable=False, primary_key=True)
    media_type: Mapped[MediaTypeLiteral | None] = mapped_column(Text, default=None)  # TODO: nullable

    mirror: Mapped[_LinkMirror | None] = relationship(
        viewonly=True, lazy="raise_on_sql", init=False, repr=False, compare=False
    )

    @property
    def mirrored_url(self) -> str | None:
        return self.mirror.public_url if self.mirror else None

    @property
    def thumbnail_url(self) -> str | None:
        return self.mirror.thumbnail_url if self.mirror else None

    @property
    def medium_url(self) -> str | None:
        return self.mirror.medium_url if self.mirror else None

    @property
    def video_url(self) -> str:
        """The page of the linked video, once a short link has been looked up."""
        return (self.mirror.video_url if self.mirror else None) or self.url

    @property
    def video_title(self) -> str | None:
        return self.mirror.video_title if self.mirror else None

    build: Mapped[Build] = relationship(back_populates="links", lazy="raise_on_sql", init=False, repr=False)


class BuildCatalogueEntry(Base):
    """The same build in another site's catalogue."""

    __tablename__ = "build_catalogue_entries"
    __table_args__ = (
        UniqueConstraint("catalogue", "entry_id", name="build_catalogue_entries_entry_key"),
        CheckConstraint("catalogue IN ('fmdb')", name="build_catalogue_entries_catalogue_check"),
        CheckConstraint("entry_id <> ''", name="build_catalogue_entries_entry_id_check"),
    )

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="build_catalogue_entries_build_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        init=False,
        compare=False,
    )
    catalogue: Mapped[str] = mapped_column(Text, primary_key=True)
    """An `ExternalCatalogue` value."""
    entry_id: Mapped[str] = mapped_column(Text, nullable=False)
    """The ID there, without any prefix the site shows, such as `2005` for FM-2005."""

    @property
    def label(self) -> str:
        return ExternalCatalogue(self.catalogue).label

    @property
    def reference(self) -> str:
        return ExternalCatalogue(self.catalogue).reference(self.entry_id)

    @property
    def url(self) -> str:
        return ExternalCatalogue(self.catalogue).url(self.entry_id)


BUILD_CLASS_BY_CATEGORY: Mapping[BuildKind, type[Build]] = {
    BuildKind.DOOR: Door,
    BuildKind.EXTENDER: Extender,
    BuildKind.UTILITY: Utility,
    BuildKind.FLYING_MACHINE: FlyingMachine,
    BuildKind.ENTRANCE: Entrance,
    BuildKind.OTHER: OtherBuild,
}


class StagedBuildEdit(Base, kw_only=True):
    """Unsaved changes from a build editor, restored when its owner reopens it. Kept for a week."""

    __tablename__ = "staged_build_edits"
    __table_args__ = (
        Index("staged_build_edits_build_id_idx", "build_id"),
        Index("staged_build_edits_saved_at_idx", "saved_at"),
    )

    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    build_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("builds.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    answers: Mapped[dict[str, Any]] = mapped_column(JSONB)
    saved_at: Mapped[Instant] = mapped_column(InstantUTC)


class BuildSourceConfirmation(Base, kw_only=True):
    """A credited creator confirmed the source and change note on this build revision."""

    __tablename__ = "build_source_confirmations"
    __table_args__ = (Index("build_source_confirmations_account_idx", "account_id"),)

    build_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("builds.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    revision: Mapped[int] = mapped_column(BigInteger)
    account_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("accounts.id", ondelete="SET NULL"))
    confirmed_at: Mapped[Instant] = mapped_column(InstantUTC(), default_factory=Instant.now, server_default=func.now())
