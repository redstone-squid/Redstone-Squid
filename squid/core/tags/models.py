"""Store tag definitions and the values assigned to individual builds.

A TagDefinition describes a restriction, pattern, or showcase label and whether
it accepts a numeric, text, or boolean value. TagAssignment applies that definition
to one build; a valueless tag records presence alone. Official definitions can
participate in record rules, while user-defined tags are limited to showcase labels.

The display name is presentation text, the stable key identifies the definition,
and the optional query name exposes it as a search field. Numeric assignments use
the definition's canonical unit even when another unit is chosen for display.
"""

from collections.abc import Sequence
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ARRAY,
    CTE,
    BigInteger,
    Boolean,
    CheckConstraint,
    ColumnElement,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    Select,
    SmallInteger,
    SQLColumnExpression,
    Text,
    UniqueConstraint,
    case,
    func,
    literal,
    select,
    text,
    true,
    tuple_,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship
from whenever import Instant

from squid.core.builds.domain.models import RESTRICTIONS, BuildKind
from squid.core.edits.revisions import Revisioned
from squid.core.pagination import Page, PageSelector, collection_page
from squid.core.persistence.base import Base
from squid.core.persistence.mixins import AuditTimestampsMixin, CreatedAtMixin, SlugMixin
from squid.core.persistence.types import InstantUTC, StrEnumText
from squid.core.tags.domain import (
    PatternGroup,
    RecordOperator,
    TagAuthority,
    TagModerationStatus,
    TagSemanticKind,
    TagValue,
    TagValueType,
)
from squid.core.tags.domain.models import TagLink
from squid.core.tags.domain.official import OfficialFamily, OfficialTag
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition


class UnitDefinition(Base, kw_only=True):
    """A unit accepted by numeric tag inputs."""

    __tablename__ = "tag_units"
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    dimension: Mapped[str] = mapped_column(Text, nullable=False)
    symbol: Mapped[str] = mapped_column(Text, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default_factory=list)
    scale_to_base: Mapped[Decimal] = mapped_column(Numeric, nullable=False)


class TagSlug(Base, kw_only=True):
    """Reserved tag URL spellings, retained after retirement."""

    __tablename__ = "tag_slugs"
    __table_args__ = (
        UniqueConstraint("slug", "tag_id", name="tag_slugs_owner_key"),
        CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="tag_slugs_format_check"),
        Index("tag_slugs_tag_id_idx", "tag_id"),
    )

    slug: Mapped[str] = mapped_column(Text, primary_key=True)
    tag_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tag_definitions.id", ondelete="SET NULL", deferrable=True, initially="DEFERRED")
    )


class TagReviewAction(CreatedAtMixin, Base, kw_only=True):
    """One staff decision about a tag or an unmatched tag name, and the builds it changed."""

    __tablename__ = "tag_review_actions"
    __table_args__ = (Index("tag_review_actions_tag_id_idx", "tag_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    reviewer_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("accounts.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    tag_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("tag_definitions.id", ondelete="SET NULL"), default=None
    )
    """The proposal or tag decided on, or None for a name no one had proposed."""
    target: Mapped[str | None] = mapped_column(Text, default=None)
    mapped: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), default_factory=list)
    failed: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), default_factory=list)


class TagDefinition(SlugMixin, AuditTimestampsMixin, Revisioned, Base, kw_only=True):
    """A canonical tag that may be assigned to builds."""

    __tablename__ = "tag_definitions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["slug", "id"],
            ["tag_slugs.slug", "tag_slugs.tag_id"],
            name="tag_definitions_slug_owner_fkey",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        CheckConstraint("revision > 0", name="tag_definitions_revision_positive"),
        Index("tag_definitions_created_by_idx", "created_by_account_id"),
        UniqueConstraint("id", "value_type", name="tag_definitions_id_value_type_key"),
        UniqueConstraint("stable_key", name="tag_definitions_stable_key_key"),
        # Rejection is final and restoring a withdrawn proposal checks its name again, so neither keeps it.
        Index(
            "tag_definitions_query_name_key",
            "query_name",
            unique=True,
            postgresql_where=text("moderation_status <> 'rejected' AND NOT withdrawn"),
        ),
        CheckConstraint(
            "authority IN ('official', 'user')",
            name="tag_definitions_authority_check",
        ),
        CheckConstraint(
            "semantic_kind IN ('restriction', 'pattern', 'showcase')",
            name="tag_definitions_semantic_kind_check",
        ),
        CheckConstraint(
            "value_type IN ('none', 'numeric', 'text', 'boolean')",
            name="tag_definitions_value_type_check",
        ),
        CheckConstraint(
            "moderation_status IN ('pending', 'approved', 'rejected', 'archived')",
            name="tag_definitions_moderation_status_check",
        ),
        CheckConstraint(
            "record_operator IS NULL OR record_operator IN ('present', 'exact', 'at_most', 'at_least')",
            name="tag_definitions_record_operator_check",
        ),
        CheckConstraint(
            "query_name IS NULL OR query_name ~ '^[a-z][a-z0-9_]{0,63}$'",
            name="tag_definitions_query_name_format_check",
        ),
        CheckConstraint(
            "(authority = 'official') OR "
            "(record_operator IS NULL AND (semantic_kind = 'showcase' OR "
            "(semantic_kind = 'restriction' AND restriction_type = 'component' AND value_type = 'none')))",
            name="tag_definitions_user_kind_check",
        ),
        CheckConstraint(
            "(semantic_kind = 'restriction' AND restriction_type IS NOT NULL) OR "
            "(semantic_kind <> 'restriction' AND restriction_type IS NULL)",
            name="tag_definitions_restriction_type_check",
        ),
        # Numeric user tags may have no unit or step. Only non-numeric tags must
        # leave all numeric metadata empty.
        CheckConstraint(
            "value_type = 'numeric' OR "
            "(canonical_unit_key IS NULL AND default_display_unit_key IS NULL AND numeric_step IS NULL)",
            name="tag_definitions_non_numeric_unit_check",
        ),
        CheckConstraint(
            "numeric_step IS NULL OR numeric_step > 0",
            name="tag_definitions_numeric_step_check",
        ),
        CheckConstraint(
            "(record_operator = 'present' AND value_type = 'none') OR "
            "(record_operator IN ('at_most', 'at_least') AND value_type = 'numeric') OR "
            "(record_operator = 'exact' AND value_type <> 'none') OR record_operator IS NULL",
            name="tag_definitions_record_operator_value_check",
        ),
        CheckConstraint("title_rank >= 0", name="tag_definitions_title_rank_check"),
        CheckConstraint("edition IN ('Java', 'Bedrock')", name="tag_definitions_edition_check"),
        Index("tag_definitions_lookup_idx", "normalized_name", "semantic_kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, default=None)
    slug: Mapped[str] = mapped_column(Text, nullable=False, server_default=FetchedValue(), init=False)
    stable_key: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str | None] = mapped_column(Text, default=None)
    previous_meanings: Mapped[list[dict[str, str | int | None]]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'")
    )
    opposite_names: Mapped[list[str]] = mapped_column(ARRAY(Text), default_factory=list, server_default=text("'{}'"))
    """Names for the absence of this tag, with the preferred title wording first."""
    rules_anchor: Mapped[str | None] = mapped_column(Text, default=None)
    build_count: Mapped[int] = query_expression(literal(0))

    query_name: Mapped[str | None] = mapped_column(Text, default=None)
    authority: Mapped[TagAuthority] = mapped_column(StrEnumText(TagAuthority), nullable=False)
    semantic_kind: Mapped[TagSemanticKind] = mapped_column(StrEnumText(TagSemanticKind), nullable=False)
    edition: Mapped[Edition | None] = mapped_column(Text, default=None)
    pattern_group: Mapped[PatternGroup | None] = mapped_column(StrEnumText(PatternGroup), default=None)
    restriction_type: Mapped[str | None] = mapped_column(Text, default=None)
    value_type: Mapped[TagValueType] = mapped_column(StrEnumText(TagValueType), nullable=False)
    record_operator: Mapped[RecordOperator | None] = mapped_column(StrEnumText(RecordOperator), default=None)
    canonical_unit: Mapped[str | None] = mapped_column(
        "canonical_unit_key",
        Text,
        ForeignKey("tag_units.key", name="tag_definitions_canonical_unit_fkey", ondelete="RESTRICT"),
        default=None,
    )
    default_display_unit: Mapped[str | None] = mapped_column(
        "default_display_unit_key",
        Text,
        ForeignKey("tag_units.key", name="tag_definitions_display_unit_fkey", ondelete="RESTRICT"),
        default=None,
    )
    canonical_unit_definition: Mapped[UnitDefinition | None] = relationship(
        foreign_keys=[canonical_unit], lazy="raise", init=False
    )
    default_display_unit_definition: Mapped[UnitDefinition | None] = relationship(
        foreign_keys=[default_display_unit], lazy="raise", init=False
    )
    numeric_step: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    render_template: Mapped[str] = mapped_column(Text, nullable=False, default="{name}")
    title_rank: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    moderation_status: Mapped[TagModerationStatus] = mapped_column(StrEnumText(TagModerationStatus), nullable=False)
    created_by_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", name="tag_definitions_created_by_account_id_fkey", ondelete="SET NULL"),
        default=None,
    )
    archived_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    declaration_digest: Mapped[str | None] = mapped_column(Text, default=None)
    """The declaration an official tag was last synced from, so a sync writes only tags that changed."""
    withdrawn: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))

    translations: Mapped[list[TagTranslation]] = relationship(
        lazy="raise", cascade="all, delete-orphan", default_factory=list, repr=False
    )

    aliases: Mapped[list[TagAlias]] = relationship(
        back_populates="definition", default_factory=list, lazy="raise_on_sql"
    )
    applicabilities: Mapped[list[TagApplicability]] = relationship(
        back_populates="definition", default_factory=list, lazy="raise_on_sql"
    )
    assignments: Mapped[list[TagAssignment]] = relationship(
        back_populates="definition", default_factory=list, lazy="raise_on_sql", repr=False
    )

    # Both leave out what only holds on some build kinds, since readers see no kind beside them.
    broader_tags: Mapped[list[TagDefinition]] = relationship(
        secondary=lambda: _IMPLIED_ON_EVERY_KIND,
        primaryjoin=lambda: TagDefinition.id == _IMPLIED_ON_EVERY_KIND.c.source_tag_id,
        secondaryjoin=lambda: TagDefinition.id == _IMPLIED_ON_EVERY_KIND.c.target_tag_id,
        order_by=lambda: (TagDefinition.normalized_name, TagDefinition.id),
        viewonly=True,
        lazy="raise_on_sql",
        init=False,
        repr=False,
    )
    narrower_tags: Mapped[list[TagDefinition]] = relationship(
        secondary=lambda: _IMPLIED_ON_EVERY_KIND,
        primaryjoin=lambda: TagDefinition.id == _IMPLIED_ON_EVERY_KIND.c.target_tag_id,
        secondaryjoin=lambda: TagDefinition.id == _IMPLIED_ON_EVERY_KIND.c.source_tag_id,
        order_by=lambda: (TagDefinition.normalized_name, TagDefinition.id),
        viewonly=True,
        lazy="raise_on_sql",
        init=False,
        repr=False,
    )

    @classmethod
    def trapdoor_id(cls) -> Select[int]:
        """Select the restriction that makes a door a trapdoor."""
        return select(cls.id).where(cls.stable_key == OFFICIAL_TAGS.trapdoor.key)

    @property
    def is_community(self) -> bool:
        return (
            self.semantic_kind == TagSemanticKind.SHOWCASE
            and self.authority == TagAuthority.USER
            and self.value_type == TagValueType.NONE
        )

    @property
    def _official(self) -> OfficialTag | None:
        return OFFICIAL_TAGS.get(self.stable_key) if self.authority == TagAuthority.OFFICIAL else None

    @property
    def family(self) -> OfficialFamily | None:
        return None if (official := self._official) is None else official.family

    @property
    def label(self) -> str:
        """The name in the reader's language. Only for display, since searches and edits use `display_name`."""
        return self.display_name if (official := self._official) is None else official.label

    @property
    def explanation(self) -> str | None:
        """The description in the reader's language. Members' descriptions stay as written."""
        return self.description if (official := self._official) is None else official.explanation

    @property
    def page_link(self) -> TagLink | None:
        if (
            self.authority != TagAuthority.OFFICIAL
            or self.semantic_kind == TagSemanticKind.SHOWCASE
            or self.withdrawn
            or self.moderation_status != TagModerationStatus.APPROVED
            or not self.slug
        ):
            return None
        return TagLink(self.stable_key, self.label, self.semantic_kind, self.slug)

    @property
    def broader_ids(self) -> list[int]:
        return [tag.id for tag in self.broader_tags]

    @property
    def applies_to(self) -> list[BuildKind]:
        if not self.applicabilities and self.semantic_kind == TagSemanticKind.SHOWCASE:
            return list(BuildKind)
        return sorted(BuildKind(item.build_kind) for item in self.applicabilities)

    @classmethod
    def choice_order(cls) -> tuple[SQLColumnExpression[Any], ...]:
        """Order filter choices by name, after the pattern modifiers in title order."""
        modifier = cls.pattern_group == PatternGroup.MODIFIER
        return case((modifier, cls.title_rank)).nulls_last(), cls.display_name, cls.id

    @property
    def rules_order(self) -> tuple[int, bool, int, str]:
        groups: tuple[str, ...] = (*PatternGroup, *RESTRICTIONS)
        group = self.pattern_group or self.restriction_type
        section = groups.index(group) if group is not None and group in groups else len(groups)
        return section, self.title_rank is None, self.title_rank or 0, self.normalized_name

    @property
    def alias_names(self) -> list[str]:
        return sorted(alias.alias for alias in self.aliases if alias.normalized_alias != self.normalized_name)

    def __post_init__(self) -> None:
        self.build_count = 0
        if not self.normalized_name:
            self.normalized_name = " ".join(self.display_name.casefold().split())


class TagTranslation(Base, kw_only=True):
    """A tag's display name in one application locale."""

    __tablename__ = "tag_translations"
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tag_definitions.id", ondelete="CASCADE"), primary_key=True, init=False
    )
    locale: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False)


class TagAlias(CreatedAtMixin, Base, kw_only=True):
    """An alternate display name for a tag."""

    __tablename__ = "tag_aliases"
    __table_args__ = (
        PrimaryKeyConstraint("tag_id", "normalized_alias"),
        Index("tag_aliases_normalized_idx", "normalized_alias"),
    )

    tag_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tag_definitions.id", name="tag_aliases_tag_id_fkey", ondelete="CASCADE"),
        init=False,
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_alias: Mapped[str] = mapped_column(Text, nullable=False)

    definition: Mapped[TagDefinition] = relationship(back_populates="aliases", lazy="raise_on_sql", default=None)


class TagApplicability(Base, kw_only=True):
    """A build kind on which a tag may be used."""

    __tablename__ = "tag_applicabilities"
    __table_args__ = (PrimaryKeyConstraint("tag_id", "build_kind"),)

    tag_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tag_definitions.id", name="tag_applicabilities_tag_id_fkey", ondelete="CASCADE"),
        init=False,
    )
    build_kind: Mapped[str] = mapped_column(Text, nullable=False)

    definition: Mapped[TagDefinition] = relationship(
        back_populates="applicabilities", lazy="raise_on_sql", default=None
    )


class TagAssignment(AuditTimestampsMixin, Base, kw_only=True, init=False):
    """A typed tag value attached to one build."""

    __tablename__ = "build_tag_assignments"
    __table_args__ = (
        Index("build_tag_assignments_created_by_idx", "created_by_account_id"),
        PrimaryKeyConstraint("build_id", "tag_id"),
        ForeignKeyConstraint(
            ["tag_id", "value_type"],
            ["tag_definitions.id", "tag_definitions.value_type"],
            name="build_tag_assignments_definition_value_fkey",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(value_type = 'none' AND num_nonnulls(numeric_value, text_value, boolean_value) = 0) OR "
            "(value_type = 'numeric' AND numeric_value IS NOT NULL "
            "AND num_nonnulls(text_value, boolean_value) = 0) OR "
            "(value_type = 'text' AND text_value IS NOT NULL "
            "AND num_nonnulls(numeric_value, boolean_value) = 0) OR "
            "(value_type = 'boolean' AND boolean_value IS NOT NULL "
            "AND num_nonnulls(numeric_value, text_value) = 0)",
            name="build_tag_assignments_typed_value_check",
        ),
        CheckConstraint(
            "numeric_value IS NULL OR numeric_value::text NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="build_tag_assignments_finite_numeric_check",
        ),
        CheckConstraint("display_order IS NULL OR display_order >= 0", name="build_tag_assignments_order_check"),
        CheckConstraint(
            "origin IN ('submitted', 'inferred', 'moderated', 'legacy_import', 'measured')",
            name="build_tag_assignments_origin_check",
        ),
        Index("build_tag_assignments_tag_build_idx", "tag_id", "build_id"),
        Index(
            "build_tag_assignments_numeric_idx",
            "tag_id",
            "numeric_value",
            "build_id",
            postgresql_where=text("numeric_value IS NOT NULL"),
        ),
        Index(
            "build_tag_assignments_text_idx",
            "tag_id",
            "text_value",
            "build_id",
            postgresql_where=text("text_value IS NOT NULL"),
        ),
    )

    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("builds.id", name="build_tag_assignments_build_id_fkey", ondelete="CASCADE"),
        init=False,
    )
    tag_id: Mapped[int] = mapped_column(BigInteger, init=False)
    definition_revision: Mapped[int | None] = mapped_column(BigInteger, default=None)
    inherited_from: Mapped[int | None] = mapped_column(BigInteger, default=None)
    value_type: Mapped[TagValueType] = mapped_column(StrEnumText(TagValueType), nullable=False)
    numeric_value: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    text_value: Mapped[str | None] = mapped_column(Text, default=None)
    boolean_value: Mapped[bool | None] = mapped_column(Boolean, default=None)
    display_unit: Mapped[str | None] = mapped_column(
        "display_unit_key",
        Text,
        ForeignKey("tag_units.key", name="build_tag_assignments_display_unit_fkey", ondelete="RESTRICT"),
        default=None,
    )
    """Unit used for presentation; the stored numeric value uses the definition's canonical unit."""
    display_unit_definition: Mapped[UnitDefinition | None] = relationship(
        foreign_keys=[display_unit], lazy="raise", init=False
    )
    display_order: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    evidence: Mapped[str | None] = mapped_column(Text, default=None)
    origin: Mapped[str] = mapped_column(Text, nullable=False, default="submitted")
    created_by_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", name="build_tag_assignments_created_by_account_id_fkey", ondelete="SET NULL"),
        default=None,
    )

    definition: Mapped[TagDefinition] = relationship(
        back_populates="assignments", lazy="raise_on_sql", default=None, cascade=""
    )

    def __init__(
        self,
        definition: TagDefinition,
        value: TagValue = None,
        display_unit: str | None = None,
        display_order: int | None = None,
        evidence: str | None = None,
        origin: str = "submitted",
        *,
        created_by_account_id: int | None = None,
    ) -> None:
        self.definition = definition
        self.definition_revision = vars(definition).get("revision")
        self.inherited_from = None
        self.value_type = definition.value_type
        self.value = value
        self.display_unit = display_unit
        self.display_order = display_order
        self.evidence = evidence
        self.origin = origin
        self.created_by_account_id = created_by_account_id
        self.created_at = self.updated_at = Instant.now()

    @property
    def listing_key(self) -> tuple[bool, int, bool, int, str, int]:
        """Sorts a build's tags the way they are listed: pattern modifiers first, in title order."""
        order, tag = self.display_order, self.definition
        modifier = tag.pattern_group == PatternGroup.MODIFIER
        title_rank = (tag.title_rank or 0) if modifier else 0
        return order is None, order or 0, not modifier, title_rank, tag.normalized_name, tag.id

    @property
    def presentation_unit(self) -> UnitDefinition | None:
        """The requested display unit, falling back to the definition's default and canonical unit."""
        return (
            self.display_unit_definition
            or self.definition.default_display_unit_definition
            or self.definition.canonical_unit_definition
        )

    @property
    def presentation_value(self) -> TagValue:
        """The value converted for presentation; stored values remain canonical."""
        return convert_display_value(self.value, self.definition.canonical_unit_definition, self.presentation_unit)

    @property
    def rendered(self) -> str:
        """The tag as readers see it, such as "Delay: 1.00 second", using the definition's template."""
        name = self.definition.display_name
        value = self.presentation_value
        if value is None:
            return name
        unit = self.presentation_unit.key if self.presentation_unit else ""
        try:
            return self.definition.render_template.format(name=name, value=value, unit=unit)
        except IndexError, KeyError, ValueError:
            return f"{name}: {value}{unit}"

    @property
    def value(self) -> TagValue:
        """The scalar stored in the column selected by the definition's value type."""
        match self.value_type:
            case TagValueType.NONE:
                return None
            case TagValueType.NUMERIC:
                return self.numeric_value
            case TagValueType.TEXT:
                return self.text_value
            case TagValueType.BOOLEAN:
                return self.boolean_value

    @value.setter
    def value(self, value: TagValue) -> None:
        """Replace the stored scalar with a value of the declared type.

        All value columns are cleared before validation. An invalid assignment
        raises ValueError and leaves those columns empty.
        """
        self.numeric_value = self.text_value = self.boolean_value = None
        match self.value_type, value:
            case TagValueType.NONE, None:
                pass
            case TagValueType.NUMERIC, Decimal():
                self.numeric_value = value
            case TagValueType.TEXT, str():
                self.text_value = value
            case TagValueType.BOOLEAN, bool():
                self.boolean_value = value
            case _:
                msg = f"Invalid {self.value_type.value} tag value: {value!r}"
                raise ValueError(msg)


class TagImplication(Base, kw_only=True):
    """A tag that is true of every build of one kind with another tag."""

    __tablename__ = "tag_implications"
    __table_args__ = (
        Index("tag_implications_target_idx", "target_tag_id"),
        PrimaryKeyConstraint("source_tag_id", "target_tag_id", "build_kind"),
        CheckConstraint("source_tag_id <> target_tag_id", name="tag_implications_distinct_check"),
    )

    source_tag_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tag_definitions.id", name="tag_implications_source_fkey", ondelete="CASCADE"),
    )
    target_tag_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tag_definitions.id", name="tag_implications_target_fkey", ondelete="CASCADE"),
    )
    build_kind: Mapped[BuildKind] = mapped_column(StrEnumText(BuildKind), nullable=False)

    @classmethod
    def met_by(cls, roots: Select[int]) -> CTE:
        """List the tags that meet each root on each build kind: the root itself and those that imply it.

        The columns are `root_id`, `build_kind` and `tag_id`.
        """
        root = roots.subquery().c[0]
        kinds = select(
            func.unnest(literal(list(BuildKind), ARRAY(StrEnumText(BuildKind)))).label("build_kind")
        ).subquery()
        met = (
            select(root.label("root_id"), kinds.c.build_kind, root.label("tag_id"))
            .join(kinds, true())
            .cte(recursive=True)
        )
        return met.union(
            select(met.c.root_id, met.c.build_kind, cls.source_tag_id).join(
                cls, (cls.target_tag_id == met.c.tag_id) & (cls.build_kind == met.c.build_kind)
            )
        )

    @classmethod
    def meets(
        cls, roots: Select[int], tag_id: SQLColumnExpression[int], build_kind: SQLColumnExpression[BuildKind]
    ) -> ColumnElement[bool]:
        """Whether `tag_id` on a build of `build_kind` is one of `roots` or implies one."""
        met = cls.met_by(roots)
        return tuple_(tag_id, build_kind).in_(select(met.c.tag_id, met.c.build_kind))


_IMPLIED_ON_EVERY_KIND = (
    select(TagImplication.source_tag_id, TagImplication.target_tag_id)
    .group_by(TagImplication.source_tag_id, TagImplication.target_tag_id)
    .having(func.count() == len(BuildKind))
    .subquery("implied_on_every_kind")
)


class OfficialTagSync(CreatedAtMixin, Base, kw_only=True):
    """A revision of the official tag definitions that a deploy applied, newest by `created_at`."""

    __tablename__ = "official_tag_syncs"

    revision: Mapped[str] = mapped_column(Text, primary_key=True)
    title_grammar: Mapped[int | None] = mapped_column(Integer, default=None)
    """The title rules it applied. Null for syncs from before this was kept."""


def convert_display_value(
    value: TagValue, canonical: UnitDefinition | None, display: UnitDefinition | None
) -> TagValue:
    """Convert a numeric canonical value to a compatible display unit."""
    if not isinstance(value, Decimal):
        return value
    return value * display_conversion_scale(canonical, display)


def display_conversion_scale(canonical: UnitDefinition | None, display: UnitDefinition | None) -> Decimal:
    """Return the factor for rendering a canonical value in a compatible display unit."""
    if canonical is None or display is None:
        return Decimal(1)
    if canonical.dimension != display.dimension:
        msg = "Display and canonical units must have the same dimension"
        raise ValueError(msg)
    return canonical.scale_to_base / display.scale_to_base


class TagListSort(StrEnum):
    ID = "id"
    DISPLAY = "display"
    RULES = "rules"

    def page(self, rows: Sequence[TagDefinition], *, selector: PageSelector, page_size: int) -> Page[TagDefinition]:
        return collection_page(
            rows,
            selector=selector,
            page_size=page_size,
            sort=self,
            identifier=lambda row: row.id,
            display_key=lambda row: row.rules_order if self is TagListSort.RULES else (row.normalized_name,),
            key_types=(int, bool, int, str) if self is TagListSort.RULES else (str,),
        )
