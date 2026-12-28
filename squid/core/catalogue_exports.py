"""Export complete catalogue listings using the same readers as interactive browsing."""

from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from typing import Protocol, override

from squid.core.actors import Actor
from squid.core.builds.application.queries import (
    BuildListSort,
    BuildQueryService,
    BuildQueryUnitOfWork,
    SemanticBuildSearch,
)
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.builds.domain.models import PublicBuildStatus
from squid.core.builds.models import Build
from squid.core.errors import ValidationError
from squid.core.exports import Download, ExportFormat, ExportTable, encode_export
from squid.core.pagination import FIRST_PAGE
from squid.core.permissions.application import PermissionService
from squid.core.persistence.unit_of_work import ExportSnapshots
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.ports import PublicRecordUnitOfWork, RecordQueryRepository
from squid.core.records.application.read_models import PublicRecordSummary, RecordListFilters, RecordListSort
from squid.core.search.application.services import SearchService, SearchUnitOfWork
from squid.core.search.domain import SearchRequest, SearchScope

BUILD_COLUMNS = {
    "id": "id",
    "catalogue_name": "json",
    "given_name": "string?",
    "category": "string",
    "status": "string",
    "width": "integer?",
    "height": "integer?",
    "depth": "integer?",
    "compatibility": "json",
    "version_spec": "string?",
}


# Each manifest field carries the projection used by both encoders.
_RECORD_FIELDS: dict[str, tuple[str, Callable[[PublicRecordSummary], object]]] = {
    "id": ("id", lambda record: str(record.record_id)),
    "catalogue_name": ("json", lambda record: asdict(record.catalogue_name)),
    "criterion": ("string", lambda record: record.criterion),
    "category_id": ("integer", lambda record: record.category_id),
    "version_id": ("integer?", lambda record: record.release.version_id if record.release else None),
    "release": ("string?", lambda record: record.release.name(record.edition) if record.release else None),
    "holder_build_ids": ("json", lambda record: [str(holder.build_id) for holder in record.holders]),
    "metrics": (
        "json",
        lambda record: {name: {"value": metric.value, "unit": metric.unit} for name, metric in record.metrics.items()},
    ),
}


def build_row(build: Build) -> dict[str, object]:
    # Read whole builds rather than summaries: an export keeps the creator's name as written,
    # even where screens hide it for repeating the catalogue name.
    return {
        "id": str(build.id),
        "catalogue_name": asdict(build.catalogue_name),
        "given_name": build.display_name,
        "category": build.category,
        "status": PublicBuildStatus.from_status(build.submission_status),
        "width": build.width,
        "height": build.height,
        "depth": build.depth,
        "compatibility": build.compatibility.to_json(),
        "version_spec": build.version_spec,
    }


class CatalogueExportUnitOfWork(BuildQueryUnitOfWork, PublicRecordUnitOfWork, SearchUnitOfWork, Protocol):
    # Both bases declare this property; the full repository satisfies each.
    @property
    @override
    def record_queries(self) -> RecordQueryRepository: ...


class CatalogueExports:
    def __init__(
        self,
        snapshots: ExportSnapshots[CatalogueExportUnitOfWork],
        semantic: SemanticBuildSearch,
        permissions: PermissionService,
        *,
        actor: Actor,
    ):
        self._actor = actor
        self.snapshots = snapshots
        self.semantic = semantic
        self.permissions = permissions

    @asynccontextmanager
    async def _readers(self) -> AsyncGenerator[tuple[BuildQueryService, PublicRecordQueryService, SearchService]]:
        async with self.snapshots() as snapshot:
            factory = snapshot.uow_factory
            builds = BuildQueryService(self.semantic, self.permissions, uow_factory=factory, actor=self._actor)
            yield (
                builds,
                PublicRecordQueryService(builds, uow_factory=factory),
                SearchService(builds=builds, uow_factory=factory),
            )

    async def builds(
        self,
        file_format: ExportFormat,
        *,
        statuses: frozenset[BuildStatus],
        submitter_account_id: int | None,
        filters: BuildListFilters,
        sort: BuildListSort,
    ) -> Download:
        async with self._readers() as (builds, _, _search):

            async def rows() -> AsyncIterator[dict[str, object]]:
                selector = FIRST_PAGE
                while True:
                    page = await builds.list_page(
                        statuses=statuses,
                        submitter_account_id=submitter_account_id,
                        filters=filters,
                        sort=sort,
                        selector=selector,
                        page_size=100,
                    )
                    for build in page.items:
                        yield build_row(build)
                    if page.next is None:
                        break
                    selector = page.next.selector()

            return await encode_export([ExportTable("builds", BUILD_COLUMNS, rows())], file_format)

    async def records(self, file_format: ExportFormat, *, filters: RecordListFilters, sort: RecordListSort) -> Download:
        async with self._readers() as (_, records, _search):

            async def rows() -> AsyncIterator[dict[str, object]]:
                selector = FIRST_PAGE
                while True:
                    page = await records.list_page(filters=filters, sort=sort, selector=selector, page_size=100)
                    for record in page.items:
                        yield {key: project(record) for key, (_, project) in _RECORD_FIELDS.items()}
                    if page.next is None:
                        break
                    selector = page.next.selector()

            columns = {key: kind for key, (kind, _) in _RECORD_FIELDS.items()}
            return await encode_export([ExportTable("records", columns, rows())], file_format)

    async def search(self, file_format: ExportFormat, request: SearchRequest) -> Download:
        build_only = request.scope == SearchScope.BUILDS and not request.group_by_build
        async with self._readers() as (builds, _records, search):

            async def rows() -> AsyncIterator[dict[str, object]]:
                offset = 0
                while True:
                    page = await search.search(replace(request, offset=offset, page_size=50))
                    ids = [int(hit.source_id) for hit in page.hits if hit.resource_kind == "build"]
                    # The request chose the statuses; get_many drops only builds the caller may not see.
                    found = {build.id: build for build in await builds.get_many(ids)} if ids else {}
                    for hit in page.hits:
                        details: dict[str, object]
                        if hit.resource_kind == "build":
                            build = found.get(int(hit.source_id))
                            if build is None:
                                continue
                            details = build_row(build)
                            if build_only:
                                yield details
                                continue
                            details["matching_records"] = [record.source_id for record in hit.records]
                            title = build.catalogue_name.inline
                        elif hit.resource_kind == "record":
                            title = hit.catalogue_name.inline
                            details = {
                                "catalogue_name": asdict(hit.catalogue_name),
                                "criterion": hit.criterion,
                                "version_id": hit.release.version_id if hit.release else None,
                                "release": hit.release.name(hit.edition) if hit.release else None,
                                "holder_build_ids": [str(holder.build_id) for holder in hit.holders],
                                "retired": hit.retired,
                            }
                        elif hit.resource_kind == "span":
                            title = hit.catalogue_name.inline
                            details = {
                                "catalogue_name": asdict(hit.catalogue_name),
                                "span": hit.span.model_dump(mode="json"),
                                "version_id": hit.release.version_id if hit.release else None,
                                "release": hit.release.name(hit.edition) if hit.release else None,
                                "ranges": [
                                    {
                                        "sizes": found.region.model_dump(mode="json"),
                                        "holder_build_ids": [str(holder.build_id) for holder in found.holders],
                                        "volume": None if found.volume is None else asdict(found.volume),
                                    }
                                    for found in hit.ranges
                                ],
                                "remaining_ranges": hit.remaining_ranges,
                            }
                        else:
                            title = hit.title
                            details = {
                                "kind": hit.metadata_kind,
                                "description": hit.description,
                                "aliases": hit.aliases,
                            }
                        yield {"kind": hit.resource_kind, "id": hit.source_id, "title": title, "details": details}
                    offset += len(page.hits)
                    if offset >= page.total:
                        break
                    if not page.hits or page.next is None:
                        msg = "Search exceeds the exportable result window. Narrow the filters."
                        raise ValidationError(msg)

            table = (
                ExportTable("builds", BUILD_COLUMNS, rows())
                if build_only
                else ExportTable("search", {"kind": "string", "id": "id", "title": "string", "details": "json"}, rows())
            )
            return await encode_export([table], file_format)
