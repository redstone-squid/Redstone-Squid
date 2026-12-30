"""Convert indexed documents to public search hits."""

from typing import Literal, cast

from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading, FormattedTitle, StoredTitleTerm
from squid.core.records.application.metrics import holder_metrics
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.search.application.results import (
    BuildSearchHit,
    MetadataSearchHit,
    MultiSizeSearchHit,
    RecordSearchHit,
    SearchHit,
)
from squid.core.search.models import SearchDocument


def public_identity(document: SearchDocument) -> tuple[Literal["build", "record", "span", "metadata"], str]:
    """Return the resource kind and source ID that search results expose for a document.

    Builds and both kinds of record keep their stored key. Every other stored kind is metadata,
    whose source ID is prefixed with the stored kind to keep it unique.
    """
    if document.resource_kind == "build":
        return "build", document.source_key
    if document.resource_kind == "record":
        return "record", document.source_key
    if document.resource_kind == "span":
        return "span", document.source_key
    return "metadata", f"{document.resource_kind}:{document.source_key}"


def document_hit(
    document: SearchDocument, score: float | None, *, holder_id: int | None = None, release: RecordRelease | None = None
) -> SearchHit:
    """Convert a document loaded with its content.

    `release` is the one to read an all-time record at, if its result is the same there.
    """
    content = document.content
    data = content.document_data
    parts = data.get("title_parts")
    formatted = FormattedTitle.from_parts(cast(list[StoredTitleTerm], parts)) if parts else None
    if document.resource_kind == "record":
        # `metric` and `build_title` describe the first ranked holder. A record without a holder
        # has no build to open, which 0 represents.
        metrics = data.get("metric", {})
        if not isinstance(metrics, dict):
            metrics = {}
        holder_ids = data.get("holder_build_ids", ())
        build_id = 0
        if isinstance(holder_ids, list | tuple) and holder_ids and type(holder_ids[0]) is int:
            build_id = holder_ids[0]
        build_title = _string(data, "build_title", content.title)
        if holder_id is not None:
            build_id = holder_id
            per_holder = data.get("holder_metrics")
            if isinstance(per_holder, dict) and isinstance(selected := per_holder.get(str(build_id)), dict):
                metrics = selected
        name = CatalogueName(
            FormalHeading(content.title, content.subtitle), _string(data, "inline_name", content.title)
        )
        criterion = RecordCriterion(_string(data, "base_title", ""))
        if formatted:
            name = formatted.render()
        restriction_ids = data.get("restriction_ids")
        if (baseline := display_baseline.get()) is not None and isinstance(restriction_ids, list):
            name = baseline.render(
                formatted or name,
                kind=_string(data, "build_kind", ""),
                ids=restriction_ids,
                record_category=True,
            )
        return RecordSearchHit(
            source_id=document.source_key,
            catalogue_name=name,
            build_id=build_id,
            build_title=build_title if build_id else name.formal.first_line,
            criterion=criterion,
            holder_build_ids=tuple(holder_ids) if isinstance(holder_ids, list | tuple) else (),
            score=score,
            metrics=holder_metrics(_string(data, "build_kind", ""), cast(dict[str, object], metrics)),
            matched_holder_id=holder_id,
            retired=document.status == "retired",
            release=RecordRelease(own["version_id"], own["major"], own["minor"], own["patch"], own.get("label"))
            if isinstance(own := data.get("release"), dict)
            else release,
            edition="Bedrock" if data.get("edition") == "Bedrock" else "Java",
        )
    if document.resource_kind == "span":
        # The backend adds the ranges, which are read from the published record.
        name = formatted or CatalogueName(FormalHeading(content.title, content.subtitle), content.title)
        restriction_ids = data.get("restriction_ids")
        baseline = display_baseline.get()
        if baseline is not None and isinstance(restriction_ids, list):
            name = baseline.render(name, kind="door", ids=restriction_ids, record_category=True)
        elif isinstance(name, FormattedTitle):
            name = name.render()
        return MultiSizeSearchHit(document.source_key, name, OpeningSpan.model_validate(data["span"]), score=score)
    if document.resource_kind == "build":
        given_name = data.get("given_name")
        name = CatalogueName(
            FormalHeading(_string(data, "canonical_title", content.title), content.subtitle), content.title
        )
        if formatted:
            name = formatted.render()
        baseline = display_baseline.get()
        if baseline is not None:
            ids = data.get("restriction_ids")
            name = baseline.render(
                formatted or name,
                kind=_string(data, "category", ""),
                ids=ids if isinstance(ids, list) else (),
                labels=_strings(data.get("restrictions")),
            )
        return BuildSearchHit(
            source_id=document.source_key,
            catalogue_name=name,
            given_name=name.distinct(given_name if isinstance(given_name, str) else None),
            status=document.status or "unknown",
            ai_generated=data.get("ai_generated") is True,
            description=content.description,
            score=score,
            tags=_strings(data.get("tags")),
            dimensions=_dimensions(data.get("dimensions")),
        )
    return MetadataSearchHit(
        source_id=public_identity(document)[1],
        title=content.title,
        metadata_kind=_string(data, "metadata_kind", document.resource_kind),
        description=content.description,
        score=score,
        slug=slug if isinstance(slug := data.get("slug"), str) else None,
        aliases=_strings(data.get("aliases")),
    )


def _strings(value: object) -> tuple[str, ...]:
    """Read a projected list of names; anything else reads as none."""
    if not isinstance(value, list | tuple):
        return ()
    return tuple(str(item) for item in cast(list[object] | tuple[object, ...], value))


def _dimensions(value: object) -> tuple[int | None, int | None, int | None]:
    """Read the projected `{"width": 3, ...}` mapping, which omits unknown dimensions."""
    if not isinstance(value, dict):
        return (None, None, None)
    mapping = cast(dict[str, object], value)

    def read(name: str) -> int | None:
        item = mapping.get(name)
        return item if type(item) is int else None

    return (read("width"), read("height"), read("depth"))


def _string(data: dict[str, object], key: str, default: str) -> str:
    value = data.get(key)
    return value if isinstance(value, str) else default
