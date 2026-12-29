"""SQLAlchemy models for indexed search projections."""

import uuid
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from whenever import Instant

from squid.config import EMBEDDING_DIMENSION
from squid.core.persistence.base import Base
from squid.core.persistence.queue_models import DeadLetterColumns, QueueColumns
from squid.core.persistence.types import InstantUTC


class SearchDocument(Base, kw_only=True):
    """A searchable resource, holding only what matching, ranking and ordering read.

    Common words match most of the catalogue, so a search can scan every row. What a result
    shows is in SearchDocumentContent to keep these rows small. Every searchable fact is a
    SearchValue row; `search_vector` and `heading_terms` are derived from those rows when
    the document is written, for fast recall and ranking.
    """

    __tablename__ = "search_documents"
    __table_args__ = (
        UniqueConstraint("resource_kind", "source_key", name="search_documents_resource_key"),
        Index("search_documents_search_vector_idx", "search_vector", postgresql_using="gin"),
        Index("search_documents_scope_idx", "resource_kind", "status"),
        Index("search_documents_catalogue_order_idx", "resource_kind", "catalogue_order", "normalized_title", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    resource_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str | None] = mapped_column(Text, default=None)
    normalized_title: Mapped[str] = mapped_column(
        Text, nullable=False, comment="Normalized title and subtitle, for title order and suggestions."
    )
    catalogue_order: Mapped[str | None] = mapped_column(
        Text,
        default=None,
        comment="A record's category catalogue order, so record listings can page through an index.",
    )
    heading_terms: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
        default_factory=list,
        comment="Distinct sorted terms of the title and subtitle, to recognize a query that names the heading.",
    )
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR,
        nullable=False,
        comment="Stored in the row (STORAGE MAIN), because fetching it from TOAST made searches several times slower.",
    )

    content: Mapped[SearchDocumentContent] = relationship(init=False, lazy="raise")


class SearchDocumentContent(Base, kw_only=True):
    """What a search result shows for its document, and the embedding of its text."""

    __tablename__ = "search_document_contents"
    __table_args__ = (
        Index(
            "search_document_contents_embedding_hnsw_idx",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_where=text("embedding IS NOT NULL"),
        ),
    )

    document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("search_documents.id", name="search_document_contents_document_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    subtitle: Mapped[str | None] = mapped_column(Text, default=None)
    description: Mapped[str | None] = mapped_column(Text, default=None)
    document_data: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"), default_factory=dict
    )
    source_hash: Mapped[str] = mapped_column(
        Text, nullable=False, comment="Digest of the whole document, to skip rewriting it unchanged."
    )
    embedding_text: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    embedding_hash: Mapped[str] = mapped_column(
        Text, nullable=False, comment="Digest of embedding_text; the embedding is kept while it matches."
    )
    embedding: Mapped[list[float] | None] = mapped_column(VECTOR(EMBEDDING_DIMENSION), default=None)
    embedding_model: Mapped[str | None] = mapped_column(Text, default=None)
    refreshed_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class SearchValue(Base, kw_only=True):
    """One typed value of a document's field, such as one of a build's creators.

    Text values keep their original text for display and highlighting, a
    normalized form for keyword comparisons, and a vector of their terms for
    word and phrase matches scoped to the field. Record holder values carry the
    holder's build ID, so a clause can be matched against a single holder.
    """

    __tablename__ = "search_values"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(text_value, numeric_value, timestamp_value, boolean_value) = 1",
            name="search_values_one_value_check",
        ),
        CheckConstraint(
            "(text_value IS NULL) = (normalized_text IS NULL) AND (text_value IS NULL) = (term_vector IS NULL)",
            name="search_values_text_forms_check",
        ),
        Index(
            "search_values_holder_idx",
            "document_id",
            "holder_build_id",
            "field_name",
            postgresql_where=text("holder_build_id IS NOT NULL"),
        ),
        Index(
            "search_values_keyword_idx",
            "field_name",
            "normalized_text",
            postgresql_where=text("normalized_text IS NOT NULL"),
        ),
        Index(
            "search_values_document_keyword_idx",
            "field_name",
            "normalized_text",
            "document_id",
            postgresql_where=text("holder_build_id IS NULL AND normalized_text IS NOT NULL"),
        ),
        Index(
            # Prefix completion uses lower(text_value) LIKE 'prefix%'. text_pattern_ops
            # lets PostgreSQL use this index when the collation's ordering differs
            # from the byte ordering needed for prefix matches.
            # Keep the operator class inside the SQL expression: postgresql_ops keys
            # do not identify this unlabeled expression. Alembic skips comparison of
            # this form, so changes must also be made explicitly in a migration.
            "search_values_text_prefix_idx",
            "field_name",
            text("lower(text_value) text_pattern_ops"),
            postgresql_where=text("text_value IS NOT NULL"),
        ),
        Index("search_values_term_vector_idx", "term_vector", postgresql_using="gin"),
        Index(
            "search_values_numeric_idx",
            "field_name",
            "numeric_value",
            postgresql_where=text("numeric_value IS NOT NULL"),
        ),
        Index(
            "search_values_timestamp_idx",
            "field_name",
            "timestamp_value",
            postgresql_where=text("timestamp_value IS NOT NULL"),
        ),
        Index(
            "search_values_boolean_idx",
            "field_name",
            "boolean_value",
            postgresql_where=text("boolean_value IS NOT NULL"),
        ),
    )

    document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("search_documents.id", name="search_values_document_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    field_name: Mapped[str] = mapped_column(Text, primary_key=True)
    ordinal: Mapped[int] = mapped_column(SmallInteger, primary_key=True, server_default=text("0"))
    holder_build_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    text_value: Mapped[str | None] = mapped_column(Text, default=None)
    normalized_text: Mapped[str | None] = mapped_column(Text, default=None)
    term_vector: Mapped[str | None] = mapped_column(TSVECTOR, default=None)
    numeric_value: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    timestamp_value: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    boolean_value: Mapped[bool | None] = mapped_column(Boolean, default=None)
    locale: Mapped[str | None] = mapped_column(Text, default=None)
    unit_sequence: Mapped[str | None] = mapped_column(Text, default=None)


class SearchTerm(Base, kw_only=True):
    """A term that some document has contained, so queries can find close spellings of a word.

    Rows are only added. A term no document still contains matches nothing, so it costs
    nothing but a row.
    """

    __tablename__ = "search_terms"
    __table_args__ = (
        Index("search_terms_grams_idx", "grams", postgresql_using="gin"),
        Index("search_terms_prefix_idx", "term", postgresql_ops={"term": "text_pattern_ops"}),
    )

    term: Mapped[str] = mapped_column(Text, primary_key=True)
    grams: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default_factory=list)


class SearchProjectionQueueItem(QueueColumns, DeadLetterColumns, Base, kw_only=True):
    """A durable request to refresh or delete a projected search resource."""

    __tablename__ = "search_projection_queue"
    __table_args__ = (
        CheckConstraint(
            "action IN ('upsert', 'delete')",
            name="search_projection_queue_action_check",
        ),
        UniqueConstraint("resource_kind", "source_key", name="search_projection_queue_resource_key"),
        Index(
            "search_projection_queue_ready_idx",
            "available_at",
            postgresql_where=text("claimed_at IS NULL AND dead_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    resource_kind: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'upsert'"))
    enqueued_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )

    available_at: Mapped[Instant] = mapped_column(
        InstantUTC(),
        nullable=False,
        server_default=func.now(),
        default_factory=Instant.now,
        comment="Earliest time a worker may claim this item; retries move it into the future.",
    )

    claim_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        default=None,
        comment="Token generated for the current claim; stale workers cannot acknowledge a newer claim.",
    )


class SearchEmbeddingQueueItem(QueueColumns, DeadLetterColumns, Base, kw_only=True):
    """A durable request to embed a search document whose embedding text changed."""

    __tablename__ = "search_embedding_queue"
    __table_args__ = (
        Index(
            "search_embedding_queue_ready_idx",
            "available_at",
            postgresql_where=text("claimed_at IS NULL AND dead_at IS NULL"),
        ),
    )

    document_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("search_documents.id", name="search_embedding_queue_document_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    source_hash: Mapped[str] = mapped_column(Text, nullable=False)
    enqueued_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )

    available_at: Mapped[Instant] = mapped_column(
        InstantUTC(),
        nullable=False,
        server_default=func.now(),
        default_factory=Instant.now,
        comment="Earliest time a worker may claim this item; retries move it into the future.",
    )

    claim_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        default=None,
        comment="Token generated for the current claim; stale workers cannot acknowledge a newer claim.",
    )


class SavedCataloguePosition(Base, kw_only=True):
    """Where an expired catalogue screen was, for its Continue button. Kept for a week."""

    __tablename__ = "catalogue_positions"
    __table_args__ = (Index("catalogue_positions_saved_at_idx", "saved_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    position: Mapped[dict[str, Any]] = mapped_column(JSONB)
    saved_at: Mapped[Instant] = mapped_column(InstantUTC)
