"""Refresh search documents from queued changes to builds, records, and metadata.

The loader turns a resource into a SearchProjection: what its hit displays, and
every searchable fact as a field value. A field can have several values, such as
the creators of a build. The store writes the document and its values in one
transaction, and leaves a document whose content has not changed untouched.

The worker processes each queued resource in a savepoint, so one failed refresh
can be retried without losing the other refreshes in the batch. refresh_search_index
commits the batch. Records read their holders' build documents and their tags'
names; a trigger on search_documents queues them when those documents change.
Embedding jobs are queued here but run separately, because their model calls
should not keep this database transaction open.
"""

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal

from sqlalchemy import Text, case, cast, delete, func, select
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from squid.core.accounts.infrastructure.attribution import attributed_credits, creator_public_ids
from squid.core.accounts.models import CreditedNameEntry
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_form import FixedDoor
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.titles import format_build_category
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.models import (
    Build,
    BuildCompatibleVersion,
    BuildCredit,
    Door,
    Entrance,
    Extender,
)
from squid.core.catalogue.domain.titles import CatalogueName, FormattedTitle, StoredTitleTerm
from squid.core.diagnostics.log_capture import work_lost
from squid.core.errors import DataIntegrityError
from squid.core.i18n import DEFAULT_LOCALE, SUPPORTED_LOCALES, localization_for
from squid.core.persistence.provenance import bind_work_attribution
from squid.core.persistence.queue import ClaimedRowQueue, QueueSpec
from squid.core.records.application.doors.categories import door_category_lookup
from squid.core.records.application.metrics import MetricUnit, snapshot_values
from squid.core.records.domain import RecordVersionShortcut
from squid.core.records.domain.categories import CategoryIdentity, ExtenderShape, PatternShape
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.spans import SpanShape
from squid.core.records.infrastructure.doors.multi_size_records import PostgresMultiSizeRecords
from squid.core.records.infrastructure.reads import (
    RecordCategory,
    RecordVersionAlias,
    TimelineCurrent,
    in_scope,
    record_in_scope,
    titled_records,
)
from squid.core.records.models import MultiSizeRecordHolder
from squid.core.search.application.results import RecordDocumentKey
from squid.core.search.domain import ACCOUNT_ID_STORAGE, FieldValue, SearchScope
from squid.core.search.domain.fields import tag_name_fields
from squid.core.search.domain.text import grams, unit_sequence
from squid.core.search.infrastructure.coverage import shared_releases
from squid.core.search.infrastructure.documents import SearchProjection, index_document
from squid.core.search.models import (
    SearchDocument,
    SearchDocumentContent,
    SearchEmbeddingQueueItem,
    SearchProjectionQueueItem,
    SearchTerm,
    SearchValue,
)
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.domain.official import Trait
from squid.core.tags.infrastructure.loading import assignment_display_options
from squid.core.tags.models import TagAssignment as TagAssignment
from squid.core.tags.models import TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.models import Version
from squid.core.worker_context import worker_execution
from squid_i18n import localization_scope

logger = logging.getLogger(__name__)
PROJECTION_MAX_ATTEMPTS = 5

SEARCH_PROJECTION_QUEUE_SPEC = QueueSpec(
    name="search_projections",
    model=SearchProjectionQueueItem,
    key=(SearchProjectionQueueItem.id,),
    available_at=SearchProjectionQueueItem.available_at,
    enqueued_at=SearchProjectionQueueItem.enqueued_at,
    claimed_at=SearchProjectionQueueItem.claimed_at,
    claim_token=SearchProjectionQueueItem.claim_token,
    attempts=SearchProjectionQueueItem.attempts,
    last_error=SearchProjectionQueueItem.last_error,
    dead_at=SearchProjectionQueueItem.dead_at,
)


@dataclass(frozen=True, slots=True)
class RecordProjectionSource:
    """A record's fields in one scope, for its search document.

    `release` is None for all-time. A retired result has no holders in its scope.
    """

    record_id: int
    criterion: str
    build_kind: str
    category_id: int
    category: CategoryIdentity
    catalogue_name: CatalogueName
    retired: bool = False
    title_parts: list[StoredTitleTerm] | None = None
    category_values: tuple[FieldValue, ...] = ()
    former_holder_ids: tuple[int, ...] = ()
    tied_build_ids: tuple[int, ...] = ()
    release: RecordRelease | None = None
    shared_releases: tuple[int, ...] = ()
    """The alias target versions with these all-time holders, which have no document of their own."""


@dataclass(frozen=True, slots=True)
class RecordHolderProjectionSource:
    """Searchable fields from one ranked record holder."""

    build_id: int
    title: str
    metric: dict[str, object]
    creators: tuple[str, ...] = ()
    account_ids: tuple[str, ...] = ()

    def values(self, build_kind: str) -> tuple[FieldValue, ...]:
        holder = self.build_id
        values = [
            FieldValue("holder", str(holder), holder),
            FieldValue("holder_title", self.title, holder, locale=DEFAULT_LOCALE),
            *(FieldValue("holder_creator", name, holder) for name in self.creators),
        ]
        values.extend(
            FieldValue(name, Decimal(value), holder)
            for name, value, unit in snapshot_values(build_kind, self.metric)
            if isinstance(value, int) and unit is not MetricUnit.DATE
        )
        return tuple(values)


@dataclass(frozen=True, slots=True)
class TagProjectionSource:
    """Tag fields needed to build its search document."""

    tag_id: int
    slug: str
    display_name: str
    semantic_kind: str
    moderation_status: str
    authority: str
    value_type: str
    query_name: str | None
    aliases: tuple[str, ...] = ()
    translations: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_definition(cls, definition: TagDefinition) -> TagProjectionSource:
        return cls(
            tag_id=definition.id,
            slug=definition.slug,
            display_name=definition.display_name,
            semantic_kind=definition.semantic_kind,
            moderation_status=definition.moderation_status,
            authority=definition.authority,
            value_type=definition.value_type,
            query_name=definition.query_name,
            aliases=tuple(definition.alias_names),
            translations=tuple(sorted((t.locale, t.label) for t in definition.translations)),
        )

    def names(self, fields: Sequence[str], *, rendered: str | None = None) -> tuple[FieldValue, ...]:
        """Share each tag's spellings across metadata, assigned builds and record categories."""
        names: dict[str, str | None] = {self.display_name: DEFAULT_LOCALE if self.authority == "official" else None}
        for locale, label in self.translations:
            names.setdefault(label, locale)
        for alias in self.aliases:
            names.setdefault(alias, None)
        values = [FieldValue(field, name, locale=locale) for field in fields for name, locale in names.items()]
        if rendered and rendered not in names:
            values.append(FieldValue("tag", rendered))
        return tuple(values)


class SearchProjectionRepository:
    """Claim projection work and atomically replace indexed documents."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        # Claims, document updates, and acknowledgements share the caller's
        # transaction so a rollback cannot leave the queue ahead of the index.
        self._queue = ClaimedRowQueue(SEARCH_PROJECTION_QUEUE_SPEC)

    async def claim(self, *, limit: int = 50) -> tuple[SearchProjectionQueueItem, ...]:
        """Lock and mark the oldest available queue items for this worker."""
        return await self._queue.claim(limit=limit, session=self._session)

    async def complete(self, item_id: int, claim_token: uuid.UUID) -> bool:
        """Remove a processed item and return True if its claim token still matches."""
        outcome = await self._queue.complete(
            (SearchProjectionQueueItem.id == item_id,),
            claim_token,
            session=self._session,
        )
        return outcome.applied

    async def retry(
        self,
        item_id: int,
        claim_token: uuid.UUID,
        attempts: int,
        error: Exception,
        *,
        max_attempts: int = PROJECTION_MAX_ATTEMPTS,
    ) -> bool:
        """Schedule another attempt, or retain exhausted work as a dead letter.

        Return True only when this call marks the item as a dead letter. A stale
        claim token leaves the item unchanged.
        """
        if max_attempts < 1:
            msg = "Projection max_attempts must be positive."
            raise ValueError(msg)
        outcome = await self._queue.fail(
            (SearchProjectionQueueItem.id == item_id,),
            claim_token,
            attempts=attempts,
            error=str(error),
            max_attempts=max_attempts,
            session=self._session,
        )
        return outcome.dead_lettered

    def token_of(self, item: SearchProjectionQueueItem) -> uuid.UUID:
        """Return the claim token from a row this store just claimed."""
        return self._queue.token_of(item)

    async def delete_document(self, resource_kind: str, source_key: str) -> None:
        """Deleting the document also removes its indexed field values and embedding job."""
        await self._session.execute(
            delete(SearchDocument).where(
                SearchDocument.resource_kind == resource_kind,
                SearchDocument.source_key == source_key,
            )
        )

    async def replace(self, projection: SearchProjection) -> int:
        """Save a document and its values unless its content is unchanged; return its database ID.

        Changed embedding text clears the old vector. Only builds queue a replacement.
        A refresh with the same text preserves any pending claim and retries.
        """
        existing = (
            await self._session.execute(
                select(SearchDocument.id, SearchDocumentContent.source_hash)
                .join(SearchDocument.content)
                .where(
                    SearchDocument.resource_kind == projection.resource_kind,
                    SearchDocument.source_key == projection.source_key,
                )
            )
        ).one_or_none()
        source_hash = projection.source_hash
        if existing is not None and existing.source_hash == source_hash:
            return existing.id
        indexed = index_document(projection)
        category_id = projection.document_data.get("category_id") if projection.resource_kind == "record" else None
        statement = insert(SearchDocument).values(
            resource_kind=projection.resource_kind,
            source_key=projection.source_key,
            status=projection.status,
            normalized_title=indexed.normalized_title,
            catalogue_order=None
            if category_id is None
            else select(RecordCategory.catalogue_order).where(RecordCategory.id == category_id).scalar_subquery(),
            heading_terms=list(indexed.heading_terms),
            search_vector=cast(indexed.search_vector, TSVECTOR),
        )
        statement = statement.on_conflict_do_update(
            constraint="search_documents_resource_key",
            set_={
                name: statement.excluded[name]
                for name in ("status", "normalized_title", "catalogue_order", "heading_terms", "search_vector")
            },
        ).returning(SearchDocument.id)
        document_id = (await self._session.execute(statement)).scalar_one()
        content = insert(SearchDocumentContent).values(
            document_id=document_id,
            title=projection.title,
            subtitle=projection.subtitle,
            description=projection.description,
            document_data=projection.document_data,
            source_hash=source_hash,
            embedding_text=indexed.embedding_text,
            embedding_hash=indexed.embedding_hash,
            refreshed_at=func.now(),
        )
        same_text = SearchDocumentContent.embedding_hash == content.excluded.embedding_hash
        content = content.on_conflict_do_update(
            index_elements=[SearchDocumentContent.document_id],
            set_={
                **{
                    name: content.excluded[name]
                    for name in (
                        "title",
                        "subtitle",
                        "description",
                        "document_data",
                        "source_hash",
                        "embedding_text",
                        "embedding_hash",
                    )
                },
                "embedding": case((same_text, SearchDocumentContent.embedding), else_=None),
                "embedding_model": case((same_text, SearchDocumentContent.embedding_model), else_=None),
                "refreshed_at": func.now(),
            },
        ).returning(SearchDocumentContent.embedding.is_(None))
        needs_embedding = (await self._session.execute(content)).scalar_one()
        await self._session.execute(delete(SearchValue).where(SearchValue.document_id == document_id))
        if indexed.values:
            await self._session.execute(
                # Keep one batch across value types instead of omitting different NULL columns per row.
                insert(SearchValue).execution_options(render_nulls=True),
                [
                    {
                        "document_id": document_id,
                        "field_name": value.field,
                        "ordinal": value.ordinal,
                        "holder_build_id": value.holder_build_id,
                        "text_value": value.text,
                        "normalized_text": value.normalized,
                        "locale": value.locale,
                        "unit_sequence": value.unit_sequence,
                        "term_vector": value.term_vector,
                        "numeric_value": value.numeric,
                        "timestamp_value": value.timestamp,
                        "boolean_value": value.boolean,
                    }
                    for value in indexed.values
                ],
            )
        if indexed.terms:
            terms = [{"term": term, "grams": list(grams(term))} for term in sorted(indexed.terms)]
            await self._session.execute(insert(SearchTerm).values(terms).on_conflict_do_nothing())
        # Retain matching record vectors, but only spend embedding calls on builds.
        if projection.resource_kind == "build" and needs_embedding and indexed.embedding_text:
            embedding_statement = insert(SearchEmbeddingQueueItem).values(
                document_id=document_id,
                source_hash=indexed.embedding_hash,
                enqueued_at=func.now(),
                available_at=func.now(),
                attempts=0,
                claimed_at=None,
                claim_token=None,
                dead_at=None,
                last_error=None,
            )
            await self._session.execute(
                embedding_statement.on_conflict_do_update(
                    index_elements=[SearchEmbeddingQueueItem.document_id],
                    set_={
                        "source_hash": embedding_statement.excluded.source_hash,
                        "enqueued_at": func.now(),
                        "available_at": func.now(),
                        "attempts": 0,
                        "claimed_at": None,
                        "claim_token": None,
                        "dead_at": None,
                        "last_error": None,
                    },
                    where=SearchEmbeddingQueueItem.source_hash != embedding_statement.excluded.source_hash,
                )
            )
        await self._session.flush()
        return document_id


class SearchProjectionLoader:
    """Build search documents from current builds, active records, and approved metadata."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def load(self, resource_kind: str, source_key: str) -> SearchProjection | None:
        """Load a searchable resource, or return None for missing, ineligible, or invalid keys."""
        if resource_kind == "record":
            key = RecordDocumentKey.parse(source_key)
            return await self._record(key) if key is not None else None
        if resource_kind == "span":
            return await self._span(int(source_key)) if source_key.isdecimal() else None
        parsed = parse_projection_key(resource_kind, source_key)
        if parsed is None:
            return None
        subtype, source_id = parsed
        if resource_kind == "build":
            return await self._build(source_id)
        if resource_kind == "metadata":
            return await self._metadata(subtype, source_id)
        return None

    async def _build(self, build_id: int) -> SearchProjection | None:
        # Gather the resource and related names needed for both display text and filters.
        build = await self._session.scalar(
            select(Build)
            .where(Build.id == build_id)
            .options(
                selectinload(Build.unresolved_tags),
                selectinload(Build.tags).options(*assignment_display_options()),
                selectinload(Build.tags).joinedload(TagAssignment.definition).selectinload(TagDefinition.aliases),
            )
        )
        if build is None:
            return None
        creator_names = tuple(
            (
                await self._session.scalars(
                    select(BuildCredit.name).where(BuildCredit.build_id == build_id).order_by(BuildCredit.position)
                )
            ).all()
        )
        version_names = tuple(
            (
                await self._session.scalars(
                    select(Version.edition + " " + Version.label)
                    .join(BuildCompatibleVersion, BuildCompatibleVersion.version_id == Version.id)
                    .where(BuildCompatibleVersion.build_id == build_id)
                    .order_by(Version.edition, Version.sort_order)
                )
            ).all()
        )
        title_parts = None
        canonical_title: str | None = None
        canonical_subtitle: str | None = None
        title_diagnostics: list[dict[str, str | list[str]]] = []
        # Keep imperfect builds searchable even when the category formatter cannot describe them.
        try:
            formatted = format_build_category(build)
            # The one-line title adds the restrictions the display title leaves out, so they
            # can match and be highlighted, and results read like catalogue rows.
            title_parts = formatted.parts()
            name = formatted.catalogue_name
            title = name.inline
            canonical_title = name.formal.first_line
            canonical_subtitle = name.formal.second_line
            title_diagnostics = [diagnostic.as_dict() for diagnostic in formatted.diagnostics]
        except (DataIntegrityError, InvalidBuildError, NotImplementedError, TypeError, ValueError) as error:
            logger.log(
                logging.WARNING
                if isinstance(error, (DataIntegrityError, InvalidBuildError, NotImplementedError))
                else logging.ERROR,
                "Using fallback search title for build %s",
                build.id,
                extra={"build_id": build.id},
                exc_info=True,
            )
            title = f"{build.category.value.capitalize() if build.category else 'Build'} #{build.id}"
        description = build.description
        approved_assignments = tuple(
            assignment for assignment in build.tags if assignment.definition.moderation_status == "approved"
        )
        assigned_tag_names = tuple(assignment.rendered for assignment in approved_assignments)
        restriction_names = tuple(
            assignment.definition.display_name
            for assignment in approved_assignments
            if assignment.definition.authority == "official" and assignment.definition.semantic_kind == "restriction"
        )
        pattern_names = tuple(
            assignment.definition.display_name
            for assignment in approved_assignments
            if assignment.definition.authority == "official" and assignment.definition.semantic_kind == "pattern"
        )
        attributed = attributed_credits()
        public_ids = creator_public_ids()
        account_ids = tuple(
            str(public_id)
            for public_id in (
                await self._session.scalars(
                    select(public_ids.c.public_id)
                    .join(attributed, attributed.c.creator_id == public_ids.c.creator_id)
                    .where(attributed.c.build_id == build_id)
                    .distinct()
                    .order_by(public_ids.c.public_id)
                )
            ).all()
        )
        size = build.pictured_size
        # An example says nothing about how an expandable or tileable door compares.
        comparable = not isinstance(build, Door) or isinstance(build.form, FixedDoor)
        dimensions = {
            name: value
            for name, value in zip(("width", "height", "depth"), size.dimensions, strict=True)
            if value is not None
        }
        assert build.submission_status is not None
        assert build.submission_time is not None and build.edited_time is not None
        # The inline name already contains both lines of the formal heading.
        values = [
            FieldValue("title", title, locale=DEFAULT_LOCALE),
            *_translated_title_values(title_parts),
            *((FieldValue("name", build.display_name),) if build.display_name else ()),
            *((FieldValue("description", description),) if description else ()),
            *build_tag_name_values(approved_assignments),
            *(FieldValue("creator", name) for name in creator_names),
            *(FieldValue(ACCOUNT_ID_STORAGE, public_id) for public_id in account_ids),
            *(FieldValue("version", name) for name in version_names),
            FieldValue("status", build.submission_status.name.lower()),
            FieldValue("kind", build.category or "unknown"),
            *(FieldValue(name, Decimal(value)) for name, value in dimensions.items() if comparable),
            *(
                FieldValue(f"tag:{assignment.tag_id}", value)
                for assignment in approved_assignments
                if (value := assignment.value) is not None
            ),
        ]
        volume, _ = size.volume
        if volume is not None and comparable:
            values.append(FieldValue("volume", Decimal(volume)))
        if isinstance(build, Entrance) and comparable:
            values.extend(
                FieldValue(name, Decimal(value))
                for name, value in zip(("door_width", "door_height", "door_depth"), build.door_dimensions, strict=True)
                if value is not None
            )
        if isinstance(build, Door | Extender) and build.orientation:
            values.append(FieldValue("orientation", build.orientation))
            if any(OFFICIAL_TAGS.has(tag.definition.stable_key, Trait.TRAPDOOR) for tag in build.tags):
                values.append(FieldValue("orientation", "Trapdoor"))
        if isinstance(build, Extender):
            if build.extension_length is not None:
                values.append(FieldValue("extender_length", Decimal(build.extension_length)))
            if build.extender_type:
                values.append(FieldValue("type", build.extender_type))
        if comparable:
            values.extend(FieldValue(name, Decimal(ticks)) for name, ticks, _ in build.timings(newest=True))
        if build.completion_at is not None:
            values.append(FieldValue("completion_at", build.completion_at))
        values.append(FieldValue("created_at", build.submission_time))
        values.append(FieldValue("updated_at", build.edited_time))
        return SearchProjection(
            resource_kind="build",
            source_key=str(build.id),
            title=title,
            subtitle=canonical_subtitle,
            description=description,
            status=build.submission_status.name.lower(),
            document_data={
                "build_id": build.id,
                "given_name": build.display_name,
                "ai_generated": bool(build.ai_generated),
                "title_parts": title_parts,
                "canonical_title": canonical_title,
                "canonical_subtitle": canonical_subtitle,
                "title_diagnostics": title_diagnostics,
                "category": build.category,
                "dimensions": dimensions,
                "creators": creator_names,
                "account_ids": account_ids,
                "restriction_ids": [
                    item.tag_id for item in approved_assignments if item.definition.semantic_kind == "restriction"
                ],
                "restrictions": restriction_names,
                "types": pattern_names,
                "tags": assigned_tag_names,
                "versions": version_names,
            },
            values=tuple(values),
        )

    async def _record(self, key: RecordDocumentKey) -> SearchProjection | None:
        """Load a record at all-time or at a release an alias targets.

        A release with the all-time holders has no document of its own. A scope without
        a current result is retired, and is searchable only if it once had one.
        """
        shared = tuple(await self._session.scalars(shared_releases(key.record_id)))
        if key.version_id in shared:
            return None
        if key.version_id is not None and not await self._session.scalar(
            select(RecordVersionAlias.version_id)
            .where(RecordVersionAlias.version_id == key.version_id)
            .exists()
            .select()
        ):
            return None
        scope = RecordVersionShortcut.ALL_TIME if key.version_id is None else str(key.version_id)
        result = await record_in_scope(self._session, record_id=key.record_id, version=scope)
        if result is None:
            return None
        current = await self._session.scalar(
            select(TimelineCurrent.id)
            .where(TimelineCurrent.record_id == key.record_id, in_scope(TimelineCurrent, key.version_id))
            .exists()
            .select()
        )
        if not (current or result.history or result.retired_at):
            return None
        titles = await titled_records(self._session, (key.record_id,))
        title_parts = titles[key.record_id][1].title_parts if key.record_id in titles else None
        ranking = result.result.ranking
        # Holder snapshots carry the record category title, so take each build's own.
        documents = await self._holder_documents(ranking.holder_ids)
        holders = tuple(
            RecordHolderProjectionSource(
                build_id=build_id,
                title=title,
                creators=creators,
                account_ids=account_ids,
                metric=dict(result.result.measurements.get(build_id, {})),
            )
            for build_id in ranking.holder_ids
            if build_id in documents
            for title, creators, account_ids in (documents[build_id],)
        )
        former = sorted(
            {build_id for period in result.history for build_id in period.build_ids} - set(ranking.holder_ids)
        )
        return build_record_projection(
            RecordProjectionSource(
                record_id=key.record_id,
                criterion=result.criterion,
                build_kind=result.build_kind,
                category_id=result.category_id,
                category=result.category,
                catalogue_name=result.name,
                retired=not current,
                title_parts=title_parts,
                category_values=await self._record_category_values(result.category),
                former_holder_ids=tuple(former),
                tied_build_ids=ranking.tied_ids,
                release=result.release,
                shared_releases=shared if key.version_id is None else (),
            ),
            holders,
        )

    async def _span(self, record_id: int) -> SearchProjection | None:
        """Load a door record that covers many sizes. Retired ones aren't searchable."""
        record = await PostgresMultiSizeRecords(lambda: self._session).get(record_id)
        if record is None or record.retired:
            return None
        name, span, query = record.title.render(), record.span, record.query
        sides = {SpanShape.HEIGHT: "door_height", SpanShape.WIDTH: "door_width"}
        winners = {id_ for region in record.result.regions for id_ in region.holder_ids}
        credited = await self._holder_documents(sorted(winners))
        return SearchProjection(
            resource_kind="span",
            source_key=str(record.id),
            title=name.formal.first_line,
            subtitle=name.formal.second_line,
            status="current",
            document_data={
                "title_parts": record.title.parts(),
                "span": span.model_dump(mode="json"),
                "restriction_ids": sorted(query.restriction_ids),
            },
            values=(
                *(
                    FieldValue("title", title, locale=DEFAULT_LOCALE)
                    for title in dict.fromkeys((name.formal.first_line, name.inline))
                ),
                *_translated_title_values(record.title.parts()),
                FieldValue("base_title", query.criterion),
                FieldValue("record_state", "current"),
                FieldValue("kind", BuildKind.DOOR),
                *((FieldValue("version_scope", "all_time"),) if record.release is None else ()),
                FieldValue("record_version", str(record.release.version_id) if record.release else "all_time"),
                *((FieldValue(sides[span.shape], Decimal(span.size)),) if span.size is not None else ()),
                FieldValue("door_depth", Decimal(span.depth)),
                FieldValue("orientation", query.orientation),
                *(() if query.pattern_ids else (FieldValue("type", "Regular"),)),
                *await self._record_tag_values(query.pattern_ids, query.restriction_ids),
                *(
                    FieldValue("creator", name)
                    for name in dict.fromkeys(n for _, ns, _ in credited.values() for n in ns)
                ),
                *(
                    FieldValue(ACCOUNT_ID_STORAGE, public_id)
                    for public_id in dict.fromkeys(i for _, _, ids in credited.values() for i in ids)
                ),
            ),
        )

    async def _holder_documents(
        self, build_ids: Sequence[int]
    ) -> dict[int, tuple[str, tuple[str, ...], tuple[str, ...]]]:
        """Read public builds' titles, credited names and creator IDs from their own documents."""
        if not build_ids:
            return {}
        rows = await self._session.execute(
            select(
                SearchDocument.source_key,
                SearchDocumentContent.title,
                SearchDocumentContent.document_data["creators"],
                SearchDocumentContent.document_data["account_ids"],
            )
            .join(SearchDocument.content)
            .where(
                SearchDocument.resource_kind == "build",
                SearchDocument.source_key.in_([str(build_id) for build_id in build_ids]),
                SearchDocument.status == "approved",
            )
        )
        return {
            int(build_id): (title, tuple(creators or ()), tuple(account_ids or ()))
            for build_id, title, creators, account_ids in rows
        }

    async def _record_category_values(self, identity: CategoryIdentity) -> tuple[FieldValue, ...]:
        values: list[FieldValue] = []
        pattern_ids: frozenset[int] = frozenset()
        if identity.kind is BuildKind.DOOR and (door := door_category_lookup(identity)) is not None:
            width, height, depth = door.opening
            values.extend(
                (
                    FieldValue("door_width", Decimal(width)),
                    FieldValue("door_height", Decimal(height)),
                    FieldValue("door_depth", Decimal(depth)),
                    FieldValue("orientation", door.orientation),
                )
            )
            pattern_ids = door.pattern_ids
            if not pattern_ids:
                values.append(FieldValue("type", "Regular"))
        elif isinstance(identity.shape, PatternShape):
            pattern_ids = frozenset(identity.shape.pattern_ids)
            if identity.shape.opening:
                values.extend(
                    FieldValue(name, Decimal(value))
                    for name, value in zip(
                        ("door_width", "door_height", "door_depth"), identity.shape.opening, strict=True
                    )
                )
        elif isinstance(identity.shape, ExtenderShape):
            shape = identity.shape
            if shape.length is not None:
                values.extend(
                    (FieldValue("extender_length", Decimal(shape.length)), FieldValue("orientation", shape.orientation))
                )
            pattern_ids = frozenset(shape.pattern_ids)
            if shape.pattern_names:
                values.append(FieldValue("type", ",".join(shape.pattern_names)))

        values.extend(await self._record_tag_values(pattern_ids, frozenset(identity.restriction_ids)))
        return tuple(values)

    async def _record_tag_values(
        self, pattern_ids: frozenset[int], restriction_ids: frozenset[int]
    ) -> tuple[FieldValue, ...]:
        values: list[FieldValue] = []
        tag_ids = pattern_ids | restriction_ids
        if tag_ids:
            values.extend(FieldValue("category_tag_id", Decimal(tag_id)) for tag_id in sorted(tag_ids))
            definitions = await self._session.scalars(
                select(TagDefinition)
                .options(joinedload(TagDefinition.aliases), joinedload(TagDefinition.translations))
                .where(
                    TagDefinition.id.in_(tag_ids),
                    TagDefinition.moderation_status == "approved",
                    TagDefinition.authority == "official",
                )
                .order_by(TagDefinition.id)
            )
            for definition in definitions.unique():
                kind = definition.semantic_kind
                if not (
                    (definition.id in pattern_ids and kind == TagSemanticKind.PATTERN)
                    or (definition.id in restriction_ids and kind == TagSemanticKind.RESTRICTION)
                ):
                    continue
                fields = tag_name_fields(kind, definition.authority, SearchScope.RECORDS)
                values.extend(TagProjectionSource.from_definition(definition).names(fields))
                if OFFICIAL_TAGS.has(definition.stable_key, Trait.TRAPDOOR):
                    values.append(FieldValue("orientation", "Trapdoor"))
        return tuple(values)

    async def _metadata(self, subtype: str, source_id: int) -> SearchProjection | None:
        if subtype == "tag":
            definition = await self._session.scalar(
                select(TagDefinition)
                .where(TagDefinition.id == source_id, TagDefinition.moderation_status == "approved")
                .options(joinedload(TagDefinition.aliases), joinedload(TagDefinition.translations))
            )
            return build_tag_projection(TagProjectionSource.from_definition(definition)) if definition else None
        if subtype == "creator":
            creator = await self._session.scalar(
                select(CreditedNameEntry).where(
                    CreditedNameEntry.id == source_id,
                    select(BuildCredit.id)
                    .join(Build, Build.id == BuildCredit.build_id)
                    .where(BuildCredit.name_id == CreditedNameEntry.id, Build.submission_status == BuildStatus.APPROVED)
                    .exists(),
                )
            )
            if creator is None:
                return None
            return _metadata_projection(
                source_key=f"creator:{source_id}",
                title=creator.name,
                subtype="creator",
                names=(FieldValue("creator", creator.name),),
                data={"name_id": source_id},
            )
        if subtype == "version":
            version = await self._session.get(Version, source_id)
            if version is None:
                return None
            title = version.name
            return _metadata_projection(
                source_key=f"version:{source_id}",
                title=title,
                subtype="version",
                names=(FieldValue("version", title),),
                data={"version_id": source_id, "edition": version.edition},
            )
        return None


class SearchProjectionWorker:
    """Process one bounded batch of projection refresh work."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._store = SearchProjectionRepository(session)
        self._loader = SearchProjectionLoader(session)

    async def process_batch(self, *, limit: int = 50) -> tuple[int, int]:
        """Process queue items and return successful and failed counts."""
        succeeded = 0
        failed = 0
        for item in await self._store.claim(limit=limit):
            # Keep plain values for retry handling. Rolling back the savepoint can
            # expire ORM attributes, whose later access would require an async reload.
            item_id = item.id
            token = self._store.token_of(item)
            attempts = item.attempts
            resource_kind = item.resource_kind
            source_key = item.source_key
            with worker_execution("search-projections", token) as execution:
                await bind_work_attribution(self._session, execution)
                try:
                    async with self._session.begin_nested():
                        if item.action == "delete":
                            await self._store.delete_document(resource_kind, source_key)
                        else:
                            projection = await self._loader.load(resource_kind, source_key)
                            if projection is None:
                                await self._store.delete_document(resource_kind, source_key)
                            else:
                                await self._store.replace(projection)
                        await self._queue_dependent_spans(resource_kind, source_key)
                        await self._store.complete(item_id, token)
                    succeeded += 1
                except Exception as error:
                    dead_lettered = await self._store.retry(item_id, token, attempts, error)
                    if dead_lettered:
                        logger.exception(
                            "Dead-lettered a search projection after repeated failures",
                            extra={
                                "squid.search.resource_kind": resource_kind,
                                "squid.search.source_key": source_key,
                                **work_lost(),
                            },
                        )
                    failed += 1
        if succeeded or failed:
            await bind_work_attribution(self._session, None, reset=True)
        return succeeded, failed

    async def _queue_dependent_spans(self, resource_kind: str, source_key: str) -> None:
        """Queue the records over many sizes that credit a changed build or carry a changed tag.

        A trigger does the same for records of one size.
        """
        if resource_kind == "build" and source_key.isdecimal():
            dependents = select(cast(MultiSizeRecordHolder.record_id, Text)).where(
                MultiSizeRecordHolder.build_id == int(source_key)
            )
        elif resource_kind == "metadata" and (parsed := parse_projection_key(resource_kind, source_key)):
            subtype, tag_id = parsed
            if subtype != "tag":
                return
            dependents = (
                select(SearchDocument.source_key)
                .join(SearchValue, SearchValue.document_id == SearchDocument.id)
                .where(
                    SearchDocument.resource_kind == "span",
                    SearchValue.field_name == "category_tag_id",
                    SearchValue.numeric_value == tag_id,
                )
            )
        else:
            return
        keys = (await self._session.scalars(dependents)).all()
        if keys:
            await self._session.execute(
                select(func.upsert_search_projection_requests("span", cast(keys, ARRAY(Text)), "upsert"))
            )


class PostgresSearchProjection:
    """Run projection work in the transaction supplied by the unit of work."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def process_batch(self, *, limit: int = 50) -> tuple[int, int]:
        return await SearchProjectionWorker(self._active_session()).process_batch(limit=limit)


def parse_projection_key(resource_kind: str, source_key: str) -> tuple[str, int] | None:
    """Return the subtype and ID encoded by a build or metadata queue key.

    Builds use a bare ID and metadata uses `subtype:ID`. Return None for another
    resource kind or a malformed key. Metadata subtypes are checked later by the loader.
    """
    if resource_kind == "build" and source_key.isdecimal():
        return "build", int(source_key)
    subtype, separator, raw_id = source_key.partition(":")
    if separator and raw_id.isdecimal() and resource_kind == "metadata":
        return subtype, int(raw_id)
    return None


def _translated_title_values(parts: list[StoredTitleTerm] | None) -> tuple[FieldValue, ...]:
    if not parts:
        return ()
    title = FormattedTitle.from_parts(parts)
    values: dict[str, str] = {}
    for locale in sorted(SUPPORTED_LOCALES - {DEFAULT_LOCALE}):
        with localization_scope(localization_for(locale)):
            name = title.render()
            values.setdefault(name.inline, locale)
            values.setdefault(name.formal.first_line, locale)
            # A complete heading can reorder or omit a label, which then needs its own value.
            headings = [unit_sequence(name.inline), unit_sequence(name.formal.first_line)]
            for token in (*title.title_tokens, *title.subtitle_tokens):
                label = token.label()
                if label != token.value and not any(unit_sequence(label) in heading for heading in headings):
                    values.setdefault(label, locale)
    return tuple(FieldValue("title", value, locale=locale) for value, locale in values.items())


def build_record_projection(
    source: RecordProjectionSource,
    holders: Sequence[RecordHolderProjectionSource] = (),
) -> SearchProjection:
    """Index a record's category in one scope, its current holders, and the builds that held or tie it."""
    first_holder = holders[0] if holders else None
    holder_ids = tuple(holder.build_id for holder in holders)
    state = "retired" if source.retired else "current"
    return SearchProjection(
        resource_kind="record",
        source_key=str(RecordDocumentKey(source.record_id, source.release.version_id if source.release else None)),
        title=source.catalogue_name.formal.first_line,
        subtitle=source.catalogue_name.formal.second_line,
        status=state,
        document_data={
            "record_id": source.record_id,
            "title_parts": source.title_parts,
            "inline_name": source.catalogue_name.inline,
            "base_title": source.criterion,
            "build_kind": source.build_kind,
            "release": asdict(source.release) if source.release is not None else None,
            "category_id": source.category_id,
            "edition": source.category.edition,
            "restriction_ids": list(source.category.restriction_ids),
            "holder_build_ids": holder_ids,
            "build_title": first_holder.title if first_holder is not None else source.catalogue_name.formal.first_line,
            "holder_metrics": {str(holder.build_id): holder.metric for holder in holders},
            "metric": first_holder.metric if first_holder is not None else {},
            "former_holder_ids": source.former_holder_ids,
            "tied_build_ids": source.tied_build_ids,
        },
        values=(
            FieldValue("title", source.catalogue_name.formal.first_line, locale=DEFAULT_LOCALE),
            *_translated_title_values(source.title_parts),
            *(
                (FieldValue("title", source.catalogue_name.inline, locale=DEFAULT_LOCALE),)
                if source.catalogue_name.inline != source.catalogue_name.formal.first_line
                else ()
            ),
            *(
                (FieldValue("subtitle", source.catalogue_name.formal.second_line, locale=DEFAULT_LOCALE),)
                if source.catalogue_name.formal.second_line
                else ()
            ),
            FieldValue("base_title", source.criterion),
            FieldValue("record_state", state),
            FieldValue("kind", source.build_kind),
            *((FieldValue("version_scope", "all_time"),) if source.release is None else ()),
            FieldValue("record_version", str(source.release.version_id) if source.release else "all_time"),
            *(FieldValue("record_version", str(version_id)) for version_id in source.shared_releases),
            *source.category_values,
            *(FieldValue("creator", name) for name in dict.fromkeys(n for holder in holders for n in holder.creators)),
            *(
                FieldValue(ACCOUNT_ID_STORAGE, public_id)
                for public_id in dict.fromkeys(i for holder in holders for i in holder.account_ids)
            ),
            *(value for holder in holders for value in holder.values(source.build_kind)),
            *(FieldValue("former_holder", Decimal(build_id)) for build_id in source.former_holder_ids),
            *(FieldValue("tied", Decimal(build_id)) for build_id in source.tied_build_ids),
        ),
    )


def build_tag_projection(source: TagProjectionSource) -> SearchProjection | None:
    """Build a tag document, or return None when the tag is not approved."""
    if source.moderation_status != "approved":
        return None
    # The semantic kind makes `kind:pattern` and `kind:restriction` answerable;
    # `kind:tag` remains alongside for clients that used the original tag query.
    return _metadata_projection(
        source_key=f"tag:{source.tag_id}",
        title=source.display_name,
        title_locale=DEFAULT_LOCALE if source.authority == "official" else None,
        subtype=source.semantic_kind,
        names=(
            FieldValue("kind", "tag"),
            *source.names((source.semantic_kind, "tag")),
            *(FieldValue("title", label, locale=locale) for locale, label in source.translations),
        ),
        data={
            "tag_id": source.tag_id,
            "slug": source.slug,
            "aliases": source.aliases,
            "translations": dict(source.translations),
            "authority": source.authority,
            "semantic_kind": source.semantic_kind,
            "value_type": source.value_type,
            "query_name": source.query_name,
        },
    )


def _metadata_projection(
    *,
    source_key: str,
    title: str,
    subtype: str,
    names: Sequence[FieldValue],
    data: dict[str, object],
    title_locale: str | None = None,
) -> SearchProjection:
    return SearchProjection(
        resource_kind="metadata",
        source_key=source_key,
        title=title,
        document_data={"metadata_kind": subtype, **data},
        values=(
            FieldValue("title", title, locale=title_locale),
            FieldValue("kind", subtype),
            *names,
        ),
    )


def build_tag_name_values(assignments: Sequence[TagAssignment]) -> tuple[FieldValue, ...]:
    """Index assigned names and aliases without changing the displayed tags."""
    values: list[FieldValue] = []
    for assignment in assignments:
        definition = assignment.definition
        fields = tag_name_fields(definition.semantic_kind, definition.authority, SearchScope.BUILDS)
        values.extend(TagProjectionSource.from_definition(definition).names(fields, rendered=assignment.rendered))
    return tuple(values)
