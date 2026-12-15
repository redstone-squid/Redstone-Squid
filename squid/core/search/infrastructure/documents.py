"""Turn a projected resource into the rows that index it.

A SearchProjection lists every searchable fact about one resource as a field value,
plus what its hit displays. index_document derives everything stored from that list:
each text value's normalized form and term vector, the document's weighted vector
for bare text, its heading terms, and digests that let unchanged documents and
embeddings be left alone.

Terms come from the shared tokenizer, and the vectors are written as literals, so
PostgreSQL indexes exactly the terms that queries and the explainer look for.
"""

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import chain

from whenever import Instant

from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldRegistry
from squid.core.search.domain import FieldValue, FreeTextWeight
from squid.core.search.domain.text import TextAnalysis, is_cjk, terms

PROJECTION_FORMAT = 2
"""Bump when the stored form of a document changes, so every document is rewritten."""

_MAX_POSITION = 16383
_MAX_POSITIONS_PER_TERM = 256
"""PostgreSQL's limits on tsvector positions."""


@dataclass(frozen=True, slots=True)
class SearchProjection:
    """The complete replacement state of one search document."""

    resource_kind: str
    source_key: str
    title: str
    subtitle: str | None = None
    description: str | None = None
    status: str | None = None
    document_data: dict[str, object] = field(default_factory=dict)
    values: tuple[FieldValue, ...] = ()

    @property
    def source_hash(self) -> str:
        return _digest(
            {
                "format": PROJECTION_FORMAT,
                "title": self.title,
                "subtitle": self.subtitle,
                "description": self.description,
                "status": self.status,
                "document_data": self.document_data,
                "values": [(v.field, v.value, v.holder_build_id, v.locale) for v in self.values],
            }
        )

    @property
    def embedded(self) -> bool:
        return self.resource_kind in {"build", "record"}


@dataclass(frozen=True, slots=True)
class IndexedValue:
    field: str
    ordinal: int
    holder_build_id: int | None
    text: str | None = None
    normalized: str | None = None
    locale: str | None = None
    unit_sequence: str | None = None
    term_vector: str | None = None
    numeric: Decimal | None = None
    timestamp: Instant | None = None
    boolean: bool | None = None


@dataclass(frozen=True, slots=True)
class IndexedDocument:
    """Everything stored for one projection."""

    projection: SearchProjection
    values: tuple[IndexedValue, ...]
    search_vector: str
    heading_terms: tuple[str, ...]
    normalized_title: str
    terms: frozenset[str]
    embedding_text: str
    embedding_hash: str

    @property
    def source_hash(self) -> str:
        return self.projection.source_hash


def index_document(projection: SearchProjection, registry: FieldRegistry = DEFAULT_FIELD_REGISTRY) -> IndexedDocument:
    """Derive the stored rows and vectors of a projection."""
    values: list[IndexedValue] = []
    ordinals: dict[str, int] = defaultdict(int)
    weighted: list[tuple[TextAnalysis, FreeTextWeight]] = []
    embedded: dict[str, None] = {}
    vocabulary: set[str] = set()
    shared_restrictions = projection.resource_kind == "record" and any(
        item.field == "category_tag_id" for item in projection.values
    )
    for item in projection.values:
        ordinal = ordinals[item.field]
        ordinals[item.field] += 1
        value = item.value
        if isinstance(value, bool):
            values.append(IndexedValue(item.field, ordinal, item.holder_build_id, boolean=value))
        elif isinstance(value, Decimal):
            values.append(IndexedValue(item.field, ordinal, item.holder_build_id, numeric=value))
        elif isinstance(value, Instant):
            values.append(IndexedValue(item.field, ordinal, item.holder_build_id, timestamp=value))
        else:
            analysis = TextAnalysis.from_value(value)
            vocabulary.update(term for term in analysis.terms if not is_cjk(term))
            # The tag document stores exact spellings. Keep their weighted positions
            # here so bare queries, phrases and existing vector hashes stay unchanged.
            if not (shared_restrictions and item.field == "restriction"):
                values.append(
                    IndexedValue(
                        item.field,
                        ordinal,
                        item.holder_build_id,
                        text=value,
                        normalized=" ".join(analysis.terms),
                        locale=item.locale,
                        unit_sequence=analysis.unit_sequence,
                        term_vector=tsvector_literal(((analysis, None),)),
                    )
                )
            definition = registry.stored(item.field)
            if definition is not None and definition.free_text is not None and analysis.terms:
                weighted.append((analysis, definition.free_text))
                if item.holder_build_id is None:
                    embedded[value] = None
    heading = terms(" ".join(part for part in (projection.title, projection.subtitle) if part))
    embedding_text = "\n".join(embedded) if projection.embedded else ""
    return IndexedDocument(
        projection=projection,
        values=tuple(values),
        search_vector=tsvector_literal(weighted),
        heading_terms=tuple(sorted(set(heading))),
        normalized_title=" ".join(heading),
        terms=frozenset(vocabulary),
        embedding_text=embedding_text,
        embedding_hash=_digest(embedding_text),
    )


def tsvector_literal(values: Iterable[tuple[TextAnalysis, FreeTextWeight | None]]) -> str:
    """Write terms as a tsvector, one value after another.

    A one-position gap separates values, so a phrase never matches across two
    values. Adjacent CJK pairs share the position of their first character.
    """
    positions: dict[str, list[str]] = defaultdict(list)
    cursor = 1
    for analysis, weight in values:
        for offset, term in chain(enumerate(analysis.terms), analysis.pairs):
            entries = positions[term]
            if len(entries) < _MAX_POSITIONS_PER_TERM:
                entries.append(f"{min(cursor + offset, _MAX_POSITION)}{weight or ''}")
        cursor += len(analysis.terms) + 1
    return " ".join(f"'{term}':{','.join(entries)}" for term, entries in positions.items())


def _digest(value: object) -> str:
    serialized = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode()).hexdigest()
