"""Persist record wording, computation bookkeeping and door queries.

Titles and their results live in `timeline_models`. RecordDefinition stores a
title's wording under one RulesRevision, identified by the rules document hash
and calculator/formatter versions. RecordDefinitionTag stores the tags a
definition requires. RecordCategoryMembership indexes the builds in each
category per scope, so a build change can find the categories it used to affect.

ComputationRun logs one published batch. RecordDrift stores differences that a
backstop recompute found but no queued change explained.
"""

import uuid

from sqlalchemy import (
    UUID,
    BigInteger,
    Boolean,
    CheckConstraint,
    ColumnElement,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import InstrumentedAttribute, Mapped, mapped_column, relationship
from sqlalchemy.sql.elements import SQLColumnExpression
from whenever import Instant

from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading, FormattedTitle, StoredTitleTerm
from squid.core.persistence.base import Base
from squid.core.persistence.queue_models import QueueColumns
from squid.core.persistence.types import InstantUTC, StrEnumText
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.models import RELEASE_KEY, MaterializationSource, RecomputeTarget, RecordTagRole
from squid.core.records.domain.regions.spans import SpanShape
from squid.core.records.timeline_models import TimelineTitle


class RecordVersionAlias(Base, kw_only=True):
    """Edition-specific shortcuts to concrete releases."""

    __tablename__ = "record_version_aliases"
    __table_args__ = (
        CheckConstraint("edition IN ('Java', 'Bedrock')", name="record_version_aliases_edition_check"),
        CheckConstraint(
            "name ~ '^[a-z][a-z0-9_-]{0,63}$' AND name <> 'all_time'",
            name="record_version_aliases_name_check",
        ),
        CheckConstraint("version_id IS NOT NULL OR name = 'up_to_date'", name="record_version_aliases_target_check"),
        ForeignKeyConstraint(
            ("edition", "version_id"),
            ("versions.edition", "versions.id"),
            name="record_version_aliases_version_fkey",
            ondelete="RESTRICT",
        ),
    )

    edition: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    version_id: Mapped[int | None] = mapped_column(SmallInteger, default=None)

    @classmethod
    def matches(cls, version_id: SQLColumnExpression[int | None], key: str) -> ColumnElement[bool]:
        """Match a fixed release, all time, or any edition's target of an alias."""
        if key == "all_time":
            return version_id.is_(None)
        if RELEASE_KEY.fullmatch(key):
            return version_id == int(key)
        return version_id.in_(select(cls.version_id).where(cls.name == key, cls.version_id.is_not(None)))


class RulesRevision(Base, kw_only=True):
    """The rules source, ranking implementation and title format used for a catalogue publication."""

    __tablename__ = "rules_revisions"
    __table_args__ = (
        UniqueConstraint(
            "rules_source_digest",
            "ranking_version",
            "title_format_version",
            name="rules_revisions_content_key",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    rules_source_digest: Mapped[str] = mapped_column(Text, nullable=False)
    """Pinned digest identifying the rules source adopted for this revision."""
    ranking_version: Mapped[str] = mapped_column(Text, nullable=False)
    """Manually advanced when eligibility or ranking changes."""
    title_format_version: Mapped[str] = mapped_column(Text, nullable=False)
    """Manually advanced when catalogue title generation changes."""
    activated_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    created_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class RecordDefinition(Base, kw_only=True):
    """The name and tags of a record under a rules revision."""

    __tablename__ = "title_definitions"
    __table_args__ = (
        CheckConstraint(
            "materialization_source IN ('eager', 'seeded', 'public_lookup')",
            name="title_definitions_materialization_source_check",
        ),
        UniqueConstraint("rules_revision_id", "title_id", name="title_definitions_identity_key"),
        Index("title_definitions_latest_idx", "title_id", "id"),
        {"comment": "The wording of one stable record title under a rules revision."},
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    record_id: Mapped[int] = mapped_column(
        "title_id",
        BigInteger,
        ForeignKey("record_timeline_titles.id", name="title_definitions_title_id_fkey", ondelete="RESTRICT"),
        nullable=False,
    )
    rules_revision_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rules_revisions.id", name="title_definitions_rules_revision_id_fkey", ondelete="RESTRICT"),
        nullable=False,
    )
    title: Mapped[TimelineTitle] = relationship(lazy="raise_on_sql", init=False, repr=False)

    first_line: Mapped[str] = mapped_column("title", Text, nullable=False)
    second_line: Mapped[str | None] = mapped_column("subtitle", Text, default=None)
    inline_name: Mapped[str] = mapped_column(Text, nullable=False)
    title_parts: Mapped[list[StoredTitleTerm] | None] = mapped_column(JSONB(none_as_null=True), default=None)
    title_diagnostics: Mapped[list[dict[str, str | list[str]]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"), default_factory=list
    )
    materialization_source: Mapped[MaterializationSource] = mapped_column(
        StrEnumText(MaterializationSource), nullable=False, server_default=text("'eager'")
    )
    created_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )

    @classmethod
    def latest_id(cls, record_id: InstrumentedAttribute[int]):
        """Select the latest definition of a record in the outer query."""
        return (
            select(cls.id)
            .where(cls.record_id == record_id)
            .order_by(cls.id.desc())
            .limit(1)
            .correlate_except(cls)
            .scalar_subquery()
        )

    @property
    def catalogue_name(self) -> CatalogueName:
        if self.title_parts:
            return FormattedTitle.from_parts(self.title_parts).render()
        return self.source_name

    @property
    def source_name(self) -> CatalogueName:
        return CatalogueName(FormalHeading(self.first_line, self.second_line), self.inline_name)

    @property
    def display_name(self) -> CatalogueName:
        if display_baseline.get() is None:
            return self.catalogue_name
        return self.name_for_category(self.title.category.identity, self.criterion)

    def name_for_category(
        self, category: CategoryIdentity, criterion: str, *, omit_criterion: bool = False, omit_size: bool = False
    ) -> CatalogueName:
        """The record's name as `category` shows it.

        `omit_size` names the category's series, the categories differing only in door opening or
        extender length. Definitions without title parts cannot drop it and keep their size.
        """
        baseline = display_baseline.get()
        identity = category if baseline else None
        if self.title_parts:
            title = FormattedTitle.from_parts(self.title_parts)
            if omit_size:
                title = title.without_size()
            if identity and baseline:
                return baseline.render(
                    title,
                    kind=identity.kind,
                    ids=identity.restriction_ids,
                    record_category=True,
                    omit_criterion=omit_criterion,
                )
            return title.render(omit_criterion=omit_criterion)
        name = identity.display_name(self.source_name) if identity else self.source_name
        return name.without_criterion(criterion) if omit_criterion else name

    def unrestricted_name(self, category: CategoryIdentity, criterion: str) -> tuple[CatalogueName, tuple[str, ...]]:
        """The record's name without its restrictions, and the restriction terms, as `category` shows them.

        Definitions without title parts cannot tell restrictions apart, so their whole name is the family.
        """
        if not self.title_parts:
            return self.name_for_category(category, criterion), ()
        title = FormattedTitle.from_parts(self.title_parts)
        ids = set(category.restriction_ids)
        terms = title.restriction_terms(ids, set())
        baseline = display_baseline.get()
        labels = (
            baseline.restriction_labels(terms, kind=category.kind, ids=ids)
            if baseline
            else tuple(term.label() for term in terms)
        )
        return title.without_restrictions(ids, set()).render(), labels

    @property
    def criterion(self) -> RecordCriterion:
        return RecordCriterion(self.title.base_title)

    @property
    def build_kind(self) -> BuildKind:
        return BuildKind(self.title.build_kind)


class RecordDefinitionTag(Base, kw_only=True):
    """A tag required by a record definition."""

    __tablename__ = "title_definition_tags"
    __table_args__ = (
        # Only restrictions identify a record category; patterns and types appear in candidate tags only.
        CheckConstraint("tag_role = 'restriction'", name="title_definition_tags_kind_check"),
        Index("title_definition_tags_lookup_idx", "tag_role", "tag_id"),
    )

    definition_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "title_definitions.id",
            name="title_definition_tags_definition_id_fkey",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    tag_role: Mapped[RecordTagRole] = mapped_column(StrEnumText(RecordTagRole), primary_key=True)
    tag_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tag_definitions.id", name="title_definition_tags_tag_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    display_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))


class RecordInputGeneration(Base, kw_only=True):
    """A permanent per-kind counter changed atomically with record invalidation."""

    __tablename__ = "record_input_generations"
    __table_args__ = (
        CheckConstraint(
            "build_kind IN ('door', 'extender', 'entrance', 'utility')", name="record_input_generations_kind_check"
        ),
        CheckConstraint("generation >= 0", name="record_input_generations_generation_check"),
    )

    build_kind: Mapped[BuildKind] = mapped_column(StrEnumText(BuildKind), primary_key=True)
    frontier_baselined: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))


class ComputationRun(Base, kw_only=True):
    """One published batch of one build kind; results and drift name the run that wrote them."""

    __tablename__ = "record_computation_runs"
    __table_args__ = (
        CheckConstraint(
            "build_kind IN ('door', 'entrance', 'extender', 'utility')",
            name="record_computation_runs_build_kind_check",
        ),
        Index("record_computation_runs_started_idx", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    rules_revision_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rules_revisions.id", name="record_computation_runs_rules_revision_id_fkey", ondelete="RESTRICT"),
        nullable=False,
    )
    build_kind: Mapped[BuildKind] = mapped_column(StrEnumText(BuildKind), nullable=False)
    full: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    input_generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    started_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    completed_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class RecordCategoryMembership(Base, kw_only=True):
    """Build IDs at the last publication of a scoped category, including deleted builds awaiting recomputation."""

    __tablename__ = "record_category_memberships"
    __table_args__ = (
        UniqueConstraint(
            "version_id",
            "category_id",
            postgresql_nulls_not_distinct=True,
            name="record_category_memberships_scope_key",
        ),
        Index("record_category_memberships_builds_idx", "build_ids", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    build_kind: Mapped[BuildKind] = mapped_column(StrEnumText(BuildKind))
    version_id: Mapped[int | None] = mapped_column(SmallInteger, ForeignKey("versions.id"))
    category_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("record_categories.id", ondelete="RESTRICT"))
    build_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger))


class RecordDrift(Base, kw_only=True):
    """A title's scope a backstop recompute changed although no queued change explained it."""

    __tablename__ = "record_drift"
    __table_args__ = (Index("record_drift_title_idx", "title_id"), Index("record_drift_run_id_idx", "run_id"))

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    run_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("record_computation_runs.id", name="record_drift_run_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    record_id: Mapped[int] = mapped_column(
        "title_id",
        BigInteger,
        ForeignKey("record_timeline_titles.id", name="record_drift_title_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    version_id: Mapped[int | None] = mapped_column(
        SmallInteger,
        ForeignKey("versions.id", name="record_drift_version_id_fkey", ondelete="CASCADE"),
        default=None,
        comment="The release that differed; null for all-time.",
    )
    detected_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    published: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, comment="Holders, gaps and members before the backstop; empty for a retired record."
    )
    computed: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, comment="The same facts as the backstop computed them; empty when it retired the record."
    )


class RecordRecomputeQueueItem(QueueColumns, Base, kw_only=True):
    """A durable request to recompute what one change affects.

    `scope_key` deduplicates requests: the kind alone for a whole-kind
    recompute, otherwise the kind and target, such as `door:build:12`.
    """

    __tablename__ = "record_recompute_queue"
    __table_args__ = (
        CheckConstraint(
            "build_kind IN ('door', 'entrance', 'extender', 'utility')",
            name="record_recompute_queue_build_kind_check",
        ),
        CheckConstraint(
            "target IN ('kind', 'backstop', 'build', 'record') "
            "AND (build_id IS NOT NULL) = (target = 'build') AND (title_id IS NOT NULL) = (target = 'record')",
            name="record_recompute_queue_target_check",
        ),
        Index("record_recompute_queue_build_idx", "build_id"),
        Index("record_recompute_queue_title_idx", "title_id"),
        Index("record_recompute_queue_kind_idx", "build_kind"),
        UniqueConstraint("scope_key", name="record_recompute_queue_scope_key_key"),
        Index("record_recompute_queue_ready_idx", "available_at", postgresql_where=text("claimed_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    scope_key: Mapped[str] = mapped_column(Text, nullable=False)
    build_kind: Mapped[BuildKind] = mapped_column(StrEnumText(BuildKind), nullable=False)
    target: Mapped[RecomputeTarget] = mapped_column(
        StrEnumText(RecomputeTarget), nullable=False, server_default=text("'kind'"), default=RecomputeTarget.KIND
    )
    # No foreign key: the deletion of a build is itself work to process.
    build_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    record_id: Mapped[int | None] = mapped_column(
        "title_id",
        BigInteger,
        ForeignKey("record_timeline_titles.id", name="record_recompute_queue_title_id_fkey", ondelete="CASCADE"),
        default=None,
    )
    reasons: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"), default_factory=list
    )
    enqueued_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )

    available_at: Mapped[Instant] = mapped_column(
        InstantUTC(),
        nullable=False,
        server_default=func.now(),
        default_factory=Instant.now,
        comment="Earliest next claim time; retry backoff advances it without changing the enqueue time.",
    )

    claim_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        default=None,
        comment="Token identifying the current claim, cleared when new work replaces it.\n\nCompletion and failure updates match this token to preserve work enqueued\nor reclaimed after the worker started.",
    )


class DoorRegionQuery(Base, kw_only=True):
    """The latest check and publication for a door record query across opening sizes."""

    __tablename__ = "door_region_queries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    identity_key: Mapped[str] = mapped_column(Text, unique=True)
    identity_document: Mapped[dict[str, object]] = mapped_column(JSONB)
    retired: Mapped[bool] = mapped_column(Boolean, default=False)
    checked_at: Mapped[Instant] = mapped_column(InstantUTC())
    latest_run_id: Mapped[int] = mapped_column(ForeignKey("record_computation_runs.id", ondelete="RESTRICT"))
    published_run_id: Mapped[int | None] = mapped_column(ForeignKey("record_computation_runs.id", ondelete="RESTRICT"))
    latest_fingerprint: Mapped[str | None] = mapped_column(Text)
    published_fingerprint: Mapped[str | None] = mapped_column(Text)


class DoorRegionSnapshot(Base, kw_only=True):
    """Content-addressed arithmetic inputs shared by regional publications."""

    __tablename__ = "door_region_snapshots"

    digest: Mapped[str] = mapped_column(Text, primary_key=True)
    document: Mapped[dict[str, object]] = mapped_column(JSONB)


class DoorRegionAttemptRow(Base, kw_only=True):
    """Immutable regional result or failure for a door record query in a computation run."""

    __tablename__ = "door_region_attempts"
    __table_args__ = (
        CheckConstraint(
            "(retired AND result IS NULL AND snapshot_digest IS NULL AND published) OR "
            "(NOT retired AND result IS NOT NULL AND snapshot_digest IS NOT NULL)",
            name="door_region_attempts_outcome_check",
        ),
        CheckConstraint(
            "NOT published OR retired OR (result->>'status' = 'exact') IS TRUE",
            name="door_region_attempts_published_check",
        ),
    )

    query_id: Mapped[int] = mapped_column(ForeignKey("door_region_queries.id", ondelete="RESTRICT"), primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("record_computation_runs.id", ondelete="RESTRICT"), primary_key=True)
    checked_at: Mapped[Instant] = mapped_column(InstantUTC())
    captured_at: Mapped[Instant | None] = mapped_column(InstantUTC())
    version_id: Mapped[int | None] = mapped_column(SmallInteger)
    snapshot_digest: Mapped[str | None] = mapped_column(ForeignKey("door_region_snapshots.digest", ondelete="RESTRICT"))
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    published: Mapped[bool] = mapped_column(Boolean)
    retired: Mapped[bool] = mapped_column(Boolean)


class MultiSizeRecord(Base, kw_only=True):
    """A smallest-door record over many openings, such as every 3 high door, within a region query.

    The row and its ID stay when the record retires, so links keep working and it can return.
    """

    __tablename__ = "door_span_records"
    __table_args__ = (
        UniqueConstraint(
            "query_id",
            "shape",
            "size",
            "depth",
            postgresql_nulls_not_distinct=True,
            name="door_span_records_identity_key",
        ),
        CheckConstraint(
            "(shape IN ('height', 'width') AND size >= 1) OR (shape IN ('square', 'any') AND size IS NULL)",
            name="door_span_records_size_check",
        ),
        CheckConstraint("depth >= 1", name="door_span_records_depth_check"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    query_id: Mapped[int] = mapped_column(ForeignKey("door_region_queries.id", ondelete="RESTRICT"))
    shape: Mapped[SpanShape] = mapped_column(StrEnumText(SpanShape))
    size: Mapped[int | None] = mapped_column(Integer)
    depth: Mapped[int] = mapped_column(Integer)
    title_parts: Mapped[list[StoredTitleTerm]] = mapped_column(JSONB)
    result: Mapped[dict[str, object]] = mapped_column(
        JSONB, comment="The last exact comparison, kept while later ones fail."
    )
    formulas: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, comment="The opening and volume formulas of each winning variant."
    )
    version_id: Mapped[int | None] = mapped_column(
        SmallInteger, comment="The release the doors were compared at; null for all-time."
    )
    changed_at: Mapped[Instant] = mapped_column(InstantUTC())
    retired: Mapped[bool] = mapped_column(Boolean, default=False)


class MultiSizeRecordHolder(Base, kw_only=True):
    """A build that wins at least one opening of a current multi-size record."""

    __tablename__ = "door_span_holders"
    __table_args__ = (Index("door_span_holders_build_idx", "build_id"),)

    record_id: Mapped[int] = mapped_column(ForeignKey("door_span_records.id", ondelete="CASCADE"), primary_key=True)
    # No foreign key: a build can be deleted while its records are being computed.
    # No foreign key: a build can be deleted while its records are being computed.
    build_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    headline: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        comment="Whether no other record the build wins implies this one, as on its page.",
    )
