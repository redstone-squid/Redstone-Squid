"""Build read and write routes."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from litestar import Request, Response, Router, get, patch, post, put
from litestar.datastructures import ResponseHeader
from litestar.di import NamedDependency, Provide
from litestar.exceptions import ValidationException
from litestar.openapi.datastructures import ResponseSpec
from litestar.openapi.spec import Example
from litestar.params import FromPath, FromQuery, JSONBody, QueryParameter
from litestar.response import File, Stream
from msgspec import Meta
from pydantic import SkipValidation

from squid.api.contract import ANONYMOUS, DEVICE, SERVICE, WEB, WEB_WRITE, browser_only, contract, transport_only
from squid.api.dependencies import (
    Application,
    BuildQueries,
    CurrentCaller,
    Permissions,
    get_build_queries,
    get_permissions,
)
from squid.api.errors import responses
from squid.api.exports import FormatParam, export_contract, export_response
from squid.api.i18n import locale_for_request
from squid.api.idempotency import edit_operation_id, reserve_edit_before_request, reserve_idempotent_before_request
from squid.api.links import relative_url_for
from squid.api.media_files import media_file
from squid.api.pagination import (
    CursorParam,
    ListResponse,
    OffsetParam,
    Page,
    PageSizeParam,
    resolve_selector,
)
from squid.api.private_responses import private_response
from squid.api.revisions import (
    EDIT_ETAG,
    IfMatch,
    InvalidRevisionError,
    RequiredIfMatch,
    RevisionRequiredError,
    expected_revision,
    revision_etag,
)
from squid.api.security import Caller, requires
from squid.api.v1.browser_views import BrowserViews
from squid.api.v1.catalogue_parameters import FlightParam, Measurements, measurement_bounds
from squid.api.v1.schemas.builds import (
    BuildChanges,
    BuildDetail,
    BuildEditReview,
    BuildStatusFilter,
    CompatibilityReportRequest,
    CompatibilityReportResult,
    DoorExpansionReview,
    DoorExpansionReviewRequest,
    DoorOpening,
    PendingVersionResultsView,
    VersionResultDecision,
    VersionResults,
    door_opening_filter,
)
from squid.api.v1.schemas.submissions import FormManifestResponse, SavedBuildFormResponse
from squid.core.builds.application import (
    BuildListSort,
    PublicBuildSummary,
)
from squid.core.builds.application.category_edits import BUILD_CATEGORY_EDIT, BuildCategoryChange
from squid.core.builds.application.edit_answers import BuildAnswers
from squid.core.builds.application.edits import BUILD_EDIT
from squid.core.builds.application.queries import BuildQueryService, BuildTagChoices, CreatorChoice
from squid.core.builds.domain import (
    AttachmentKind,
    BuildListFilters,
    BuildStatus,
    DoorOpeningFilter,
    DoorOrientation,
    ExtenderDirectionLiteral,
    OpeningChoice,
)
from squid.core.builds.domain.door_openings import OpeningCheck
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.errors import (
    BuildNotFoundError,
)
from squid.core.builds.history import PublicBuildRevision
from squid.core.builds.models import Build
from squid.core.conversations.domain import TimelineEntry
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, Revision
from squid.core.exports import ExportFormat
from squid.core.filters import MatchMode, SetMatchMode
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_RECLASSIFY,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_SUBMIT,
)
from squid.core.records.application.preview import RecordPreview
from squid.core.versions.domain import Edition
from squid.runtime import ApiApplication

UserWriter = CurrentCaller


@patch(
    "/{build_id:int}",
    responses={
        **responses(400, 401, 403, 404, 409, 412, 422, 503),
        202: ResponseSpec(
            BuildEditReview,
            description="The proposed edit awaits a vote. The build is its current state.",
            generate_examples=False,
        ),
    },
    before_request=reserve_edit_before_request,
    guards=[requires(BUILD_SUBMISSION_CREATE)],
    dependencies={"operation_id": Provide(edit_operation_id, sync_to_thread=False)},
    operation_id="builds_update",
    security=[WEB_WRITE],
    opt={
        **contract(cli=browser_only()),
        "responses": {
            "200": {"headers": {"ETag": {"$ref": "#/components/headers/EditETag"}}},
            "202": {
                "headers": {
                    "ETag": {"$ref": "#/components/headers/EditETag"},
                    "Build-Edit-Vote": {"description": "Review vote ID.", "schema": {"type": "integer"}},
                    "Location": {
                        "description": "Review vote URL.",
                        "schema": {"type": "string", "format": "uri-reference"},
                    },
                },
                "links": {
                    "GetReviewVote": {
                        "operationId": "vote_session_get",
                        "parameters": {"vote_session_id": "$response.body#/review_vote_id"},
                    }
                },
            },
        },
    },
    status_code=200,
)
async def edit_build(
    request: Request,
    build_id: FromPath[int],
    data: JSONBody[BuildChanges],
    application: Application,
    caller: UserWriter,
    operation_id: NamedDependency[UUID],
    if_match: IfMatch = None,
) -> Response[BuildDetail]:
    """Apply a permitted build edit or submit it for review."""
    caller.require_account_id()
    expected = expected_revision(EditTarget.build(build_id), if_match)
    if expected.value == 0:
        raise InvalidRevisionError
    result = await application.edits.execute(
        EditCommand(
            BUILD_EDIT,
            (expected,),
            EditValues.of(data.document()),
            operation_id,
        )
    )
    build = await application.builds.get(build_id)
    if build is None:
        raise BuildNotFoundError(build_id)
    detail = BuildDetail.from_domain(build, await application.public_records.build_holdings(build_id))
    headers = {"ETag": build_etag(build)}
    if (vote_id := result.outcome.review_vote_id) is not None:
        review_url = relative_url_for(request, "get_vote_session", vote_session_id=vote_id)
        headers.update({"Location": review_url, "Build-Edit-Vote": str(vote_id)})
        return Response(BuildEditReview.from_detail(detail, vote_id, review_url), status_code=202, headers=headers)
    return Response(detail, headers=headers)


@put(
    "/{build_id:int}/category",
    responses=responses(400, 401, 403, 404, 409, 412, 422, 428, 503),
    response_headers=[EDIT_ETAG],
    before_request=reserve_edit_before_request,
    guards=[requires(BUILD_SUBMISSION_RECLASSIFY)],
    dependencies={"operation_id": Provide(edit_operation_id, sync_to_thread=False)},
    operation_id="builds_change_category",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
)
async def change_build_category(
    build_id: FromPath[int],
    data: JSONBody[BuildCategoryChange],
    application: Application,
    caller: UserWriter,
    operation_id: NamedDependency[UUID],
    if_match: RequiredIfMatch = None,
) -> Response[BuildDetail]:
    """Move a build to another category, keeping its ID and shared facts. Requires If-Match.

    Facts particular to the new category start empty unless given; edit the build to add them.
    Facts particular to the old one stay in its history.
    """
    caller.require_account_id()
    if if_match is None:
        raise RevisionRequiredError
    expected = expected_revision(EditTarget.build(build_id), if_match)
    if expected.value == 0:
        raise InvalidRevisionError
    await application.edits.execute(
        EditCommand(
            BUILD_CATEGORY_EDIT,
            (expected,),
            EditValues.of(data.model_dump(mode="json", exclude_none=True)),
            operation_id,
        )
    )
    build = await application.builds.get(build_id)
    if build is None:
        raise BuildNotFoundError(build_id)
    detail = BuildDetail.from_domain(build, await application.public_records.build_holdings(build_id))
    return Response(detail, headers={"ETag": build_etag(build)})


BuildFilters = NamedDependency[SkipValidation[BuildListFilters]]


def build_filters(
    category: Annotated[
        list[BuildKind] | None,
        QueryParameter(description="Build category, for example Door. Repeat category to match any selected value."),
    ] = None,
    version_id: Annotated[
        list[Annotated[int, Meta(ge=1)]] | None,
        QueryParameter(
            description="Compatible release ID from /v1/versions. Repeat version_id and use version_match to select any or all."
        ),
    ] = None,
    version: Annotated[
        str | None,
        QueryParameter(
            description="Compatible release number, for example 1.21.5. Set edition too, since both editions can use a number.",
            max_length=40,
        ),
    ] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    creator_id: FromQuery[list[UUID] | None] = None,
    creator_name_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    creator_id_match: FromQuery[MatchMode] = MatchMode.ANY,
    creator_match: FromQuery[SetMatchMode] = SetMatchMode.ANY,
    version_match: FromQuery[MatchMode] = MatchMode.ANY,
    tag_match: FromQuery[MatchMode] = MatchMode.ALL,
    q: Annotated[str, QueryParameter(max_length=1_000)] = "",
    edition: FromQuery[Edition | None] = None,
    door_orientation: FromQuery[list[DoorOrientation] | None] = None,
    extender_direction: FromQuery[list[ExtenderDirectionLiteral] | None] = None,
    flight: FlightParam = None,
    pattern_slug: FromQuery[list[str] | None] = None,
    pattern_match: FromQuery[SetMatchMode] = SetMatchMode.ANY,
    restriction_slug: FromQuery[list[str] | None] = None,
    restriction_match: FromQuery[SetMatchMode] = SetMatchMode.ALL,
    has: Annotated[
        list[AttachmentKind] | None,
        QueryParameter(description="Media the build must have. Repeat the field to require several."),
    ] = None,
    *,
    measurements: Measurements,
) -> BuildListFilters:
    return BuildListFilters(
        tuple(dict.fromkeys(category or ())),
        tuple(dict.fromkeys(version_id or ())),
        version,
        tag_ids=tuple(dict.fromkeys(tag_id or ())),
        tag_slugs=tuple(dict.fromkeys(tag_slug or ())),
        creator_ids=tuple(dict.fromkeys(creator_id or ())),
        creator_name_ids=tuple(dict.fromkeys(creator_name_id or ())),
        creator_id_match=creator_id_match,
        creator_match=creator_match,
        query=q.strip(),
        lenient_query=True,
        edition=edition,
        door_orientations=tuple(dict.fromkeys(door_orientation or ())),
        extender_directions=tuple(dict.fromkeys(extender_direction or ())),
        flight=flight,
        pattern_slugs=tuple(dict.fromkeys(pattern_slug or ())),
        pattern_match=pattern_match,
        restriction_slugs=tuple(dict.fromkeys(restriction_slug or ())),
        restriction_match=restriction_match,
        measurements=measurements,
        attachments=tuple(dict.fromkeys(has or ())),
        version_match=version_match,
        tag_match=tag_match,
    )


async def build_listing(
    permissions: Permissions,
    caller: CurrentCaller,
    door_opening: DoorOpeningFilter,
    filters: BuildFilters,
    status: FromQuery[list[BuildStatusFilter] | None] = None,
    submitted_by: FromQuery[Literal["me"] | None] = None,
    *,
    unattributed: bool = False,
) -> tuple[frozenset[BuildStatus], int | None, BuildListFilters]:
    if unattributed and not filters.creator_name_ids:
        detail = "unattributed needs creator_name_id."
        raise ValidationException(detail)
    submitter_id = caller.require_account_id() if submitted_by is not None else None
    if status:
        statuses = frozenset(item.to_domain() for item in status)
    else:
        statuses = frozenset(BuildStatus) if submitter_id is not None else frozenset({BuildStatus.APPROVED})
    if statuses != frozenset({BuildStatus.APPROVED}) and submitter_id is None:
        await _require_pending_view(permissions, caller)
    return (
        statuses,
        submitter_id,
        replace(filters, unattributed=unattributed, door_opening=door_opening),
    )


@get(
    "/export",
    operation_id="builds_export",
    responses=responses(400, 401, 403, 422, 429, 503),
    security=[ANONYMOUS, SERVICE, WEB, DEVICE],
    opt={**contract(cli=transport_only()), "responses": export_contract()},
    media_type="application/octet-stream",
)
async def export_builds(
    application: Application,
    request: Request,
    caller: CurrentCaller,
    permissions: Permissions,
    door_opening: DoorOpening,
    filters: BuildFilters,
    status: FromQuery[list[BuildStatusFilter] | None] = None,
    unattributed: FromQuery[bool] = False,
    submitted_by: FromQuery[Literal["me"] | None] = None,
    sort: FromQuery[BuildListSort] = BuildListSort.ID,
    file_format: FormatParam = ExportFormat.JSON,
) -> Stream:
    """Download all matching builds results in display order."""
    statuses, submitter_id, filters = await build_listing(
        permissions,
        caller,
        door_opening,
        filters,
        status,
        submitted_by,
        unattributed=unattributed,
    )
    download = await application.catalogue_exports.builds(
        file_format, statuses=statuses, submitter_account_id=submitter_id, filters=filters, sort=sort
    )
    return export_response(request, "builds", download)


@get(
    "/{build_id:int}",
    responses=responses(
        404,
        422,
        503,
        describe={404: "No approved build with this identifier. A pending build answers 404 as well."},
    ),
    operation_id="builds_get",
    response_headers=[ResponseHeader(name="Cache-Control", value="private, no-store"), EDIT_ETAG],
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_build(
    request: Request,
    build_id: FromPath[int],
    build_queries: BuildQueries,
    application: Application,
    caller: CurrentCaller,
) -> Response[BuildDetail]:
    """Return one approved public build.

    Pending and rejected builds return 404, as do missing builds. This endpoint does
    not expose unpublished submissions, even to callers who can view them elsewhere.
    """
    build = await build_queries.get_public(build_id)
    detail = await BrowserViews(application, caller).build(build, request)
    return Response(detail, headers={"ETag": build_etag(build)})


@get(
    "/{build_id:int}/summary",
    responses=responses(404, 422, 503),
    operation_id="builds_summary_get",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_build_summary(build_id: FromPath[int], build_queries: BuildQueries) -> PublicBuildSummary:
    """Return one approved build as listings show it, such as for a link preview. Other builds answer 404."""
    return await build_queries.get_public_summary(build_id)


@get(
    "/{build_id:int}/opening",
    responses=responses(400, 404, 422, 503),
    operation_id="builds_opening",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def check_build_opening(
    build_id: FromPath[int],
    build_queries: BuildQueries,
    opening: Annotated[
        str | None,
        QueryParameter(
            description="One opening, such as 5x3 or 5x3x2. Without it, the opening the door's page starts from.",
            examples=[Example(value="5x3")],
        ),
    ] = None,
) -> OpeningCheck:
    """Measure an expandable door at one opening, calculated from its formulas."""
    return await build_queries.check_opening(
        build_id, None if opening is None else DoorOpeningFilter.parse_one(opening)
    )


@get(
    "/{build_id:int}/similar",
    responses=responses(404, 422, 503),
    operation_id="builds_similar",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def list_similar_builds(build_id: FromPath[int], build_queries: BuildQueries) -> list[PublicBuildSummary]:
    """List up to five approved builds like this one: same opening first, then shared tags and close size."""
    return list(await build_queries.similar(build_id))


@get(
    "/{build_id:int}/records",
    operation_id="builds_records",
    responses=responses(404, 422),
    security=[ANONYMOUS, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def build_records(
    build_id: FromPath[int],
    application: Application,
    release_id: FromQuery[Annotated[int, Meta(ge=1, le=32767)] | None] = None,
) -> RecordPreview:
    """Return qualifying categories, current holders and metric differences. Defaults to all-time."""
    return await application.record_previews.build(build_id, release_id)


@get(
    "/{build_id:int}/compare/{other_id:int}",
    operation_id="builds_compare",
    responses=responses(404),
    security=[ANONYMOUS, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def compare_builds(
    build_id: FromPath[int], other_id: FromPath[int], build_queries: BuildQueries
) -> tuple[PublicBuildSummary, PublicBuildSummary]:
    """Return both builds' catalogue measurements, restrictions and releases in URL order."""
    return await build_queries.compare(build_id, other_id)


@get(
    "/{build_id:int}/history",
    responses=responses(404, 422, 503),
    security=[ANONYMOUS],
    response_class=ListResponse,
    operation_id="builds_history_list",
    opt=contract(cli=transport_only()),
)
async def get_build_history(
    request: Request,
    build_id: FromPath[int],
    build_queries: BuildQueries,
    application: Application,
    caller: CurrentCaller,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
    offset: OffsetParam = None,
    page_size: PageSizeParam = 20,
) -> Page[PublicBuildRevision]:
    """List published revisions newest first, with changes to public build fields."""
    manifest = await application.submission_forms.edit_manifest(locale=locale_for_request(request))
    labels = {field.id: field.label for category in manifest.categories for field in manifest.fields_for(category.code)}
    history = await build_queries.public_history(
        build_id, labels, selector=resolve_selector(offset=offset, cursor=cursor, sort=sort), page_size=page_size
    )
    return Page.from_domain(history)


@get(
    "/{build_id:int}/form",
    responses=responses(401, 403, 404, 422, 503),
    guards=[requires(BUILD_SUBMISSION_EDIT)],
    security=[WEB],
    response_headers=[ResponseHeader(name="Cache-Control", value="private, no-store"), EDIT_ETAG],
    operation_id="builds_edit_form_get",
    opt=contract(cli=browser_only()),
)
async def get_build_form(
    request: Request,
    build_id: FromPath[int],
    build_queries: BuildQueries,
    application: Application,
    caller: CurrentCaller,
) -> Response[SavedBuildFormResponse]:
    """Read an approved build in the moderator editor's form vocabulary."""
    build = await build_queries.get_public(build_id)
    manifest = await application.submission_forms.edit_manifest(locale=locale_for_request(request))
    saved = BuildAnswers.of(build)
    content = SavedBuildFormResponse.model_validate(
        {
            "revision": build.revision,
            "category": build.category.value,
            "manifest": FormManifestResponse.from_domain(manifest),
            "answers": saved.answers,
            "unresolved": saved.unresolved,
        }
    )
    return Response(content, headers={"ETag": build_etag(build)})


async def _reviewable[T](
    build_id: int,
    read: Callable[..., Awaitable[T | None]],
    application: ApiApplication,
    build_queries: BuildQueryService,
    caller: Caller,
) -> tuple[T, bool]:
    """Read a build's media, and whether anyone may see it.

    `read` takes `unreviewed`, which is True only for a viewer who can see the build
    before it is approved: its submitter, reviewers, and signed-in users while its vote is open.
    """
    if content := await read(unreviewed=False):
        return content, True
    if await build_queries.get_access(build_id) is not None or (
        caller.account_id is not None and await application.viewer_queries.may_vote_on(build_id)
    ):
        content = await read(unreviewed=True)
    if not content:
        raise BuildNotFoundError(build_id)
    return content, False


@get(
    "/{build_id:int}/images/{mirror_id:uuid}",
    responses=responses(404),
    operation_id="build_mirrored_image_get",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
    media_type="application/octet-stream",
)
async def get_mirrored_image(
    build_id: FromPath[int],
    mirror_id: FromPath[UUID],
    application: Application,
    build_queries: BuildQueries,
    caller: CurrentCaller,
) -> Response[bytes]:
    """Serve the saved image of a link the viewer can see."""
    media = application.published_build_media
    if media is None:
        raise BuildNotFoundError(build_id)
    (mime, content), _ = await _reviewable(
        build_id,
        partial(media.mirror_content, build_id, mirror_id),
        application,
        build_queries,
        caller,
    )
    return Response(
        content, media_type=mime, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    )


@get(
    "/{build_id:int}/images/{mirror_id:uuid}/thumbnail",
    responses=responses(404),
    operation_id="build_thumbnail_get",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
    media_type="image/webp",
)
async def get_thumbnail(
    build_id: FromPath[int],
    mirror_id: FromPath[UUID],
    application: Application,
    build_queries: BuildQueries,
    caller: CurrentCaller,
    size: FromQuery[Literal["square", "medium"]] = "square",
) -> Response[bytes]:
    """Serve a WebP preview of a build link the viewer can see."""
    media = application.published_build_media
    if media is None:
        raise BuildNotFoundError(build_id)
    return _thumbnail_response(
        *await _reviewable(
            build_id,
            partial(media.thumbnail_content, build_id, mirror_id, medium=size == "medium"),
            application,
            build_queries,
            caller,
        )
    )


@get(
    "/{build_id:int}/media/{upload_id:uuid}/thumbnail",
    responses=responses(404),
    operation_id="build_retained_thumbnail_get",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
    media_type="image/webp",
)
async def get_retained_thumbnail(
    build_id: FromPath[int],
    upload_id: FromPath[UUID],
    application: Application,
    build_queries: BuildQueries,
    caller: CurrentCaller,
    size: FromQuery[Literal["square", "medium"]] = "square",
) -> Response[bytes]:
    """Serve a WebP preview of an upload on a build the viewer can see."""
    media = application.published_build_media
    if media is None:
        raise BuildNotFoundError(build_id)
    return _thumbnail_response(
        *await _reviewable(
            build_id,
            partial(media.retained_preview_content, build_id, upload_id, medium=size == "medium"),
            application,
            build_queries,
            caller,
        )
    )


def _thumbnail_response(content: bytes, public: bool) -> Response[bytes]:
    return Response(
        content,
        media_type="image/webp",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": f"{'public' if public else 'private'}, max-age=300",
        },
    )


@get(
    "/{build_id:int}/media/{upload_id:uuid}/content",
    responses=responses(404, 503),
    operation_id="build_media_content_get",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
    media_type="application/octet-stream",
)
async def get_build_media(
    build_id: FromPath[int],
    upload_id: FromPath[UUID],
    application: Application,
    build_queries: BuildQueries,
    caller: CurrentCaller,
) -> File:
    """Serve a retained media output while its build is approved, or to whoever can review it before then."""
    media = application.published_build_media
    if media is None:
        raise BuildNotFoundError(build_id)
    (artifact, *_), _ = await _reviewable(
        build_id,
        partial(media.outputs, build_id, upload_id=upload_id),
        application,
        build_queries,
        caller,
    )

    async def fetch(path: Path) -> str:
        downloaded = await media.artifacts.get_path(artifact.object_key, path, max_bytes=artifact.byte_size)
        if downloaded is None or downloaded.byte_size != artifact.byte_size or downloaded.sha256 != artifact.sha256:
            raise BuildNotFoundError(build_id)
        return artifact.content_type

    return await media_file(fetch)


@get(
    "/choices",
    responses=responses(400, 401, 403, 422, 503),
    response_class=ListResponse,
    operation_id="builds_choices",
    security=[ANONYMOUS, SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_build_tag_choices(
    build_queries: BuildQueries,
    permissions: Permissions,
    caller: CurrentCaller,
    door_opening: DoorOpening,
    filters: BuildFilters,
    status: FromQuery[list[BuildStatusFilter] | None] = None,
    unattributed: FromQuery[bool] = False,
    submitted_by: FromQuery[Literal["me"] | None] = None,
) -> Response[BuildTagChoices]:
    """List approved tag choices, each with the builds that have it among those the other filters leave."""
    statuses, submitter_id, filters = await build_listing(
        permissions, caller, door_opening, filters, status, submitted_by, unattributed=unattributed
    )
    choices = await build_queries.tag_choices(statuses, submitter_id, filters)
    personal = submitter_id is not None or statuses != frozenset({BuildStatus.APPROVED})
    return ListResponse(choices, headers={"Cache-Control": "no-store"} if personal else None)


@post(
    "/door-expansion/review",
    status_code=200,
    responses=responses(400, 422),
    operation_id="builds_review_door_expansion",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def review_door_expansion(
    data: JSONBody[DoorExpansionReviewRequest], caller: CurrentCaller
) -> DoorExpansionReview:
    """Check a door's expansion facts against its measured opening, as editors do while typing."""
    review = NormalizedExpansion.from_source(data.expansion).review(data.opening)
    return DoorExpansionReview.from_review(review)


@get(
    "/openings",
    responses=responses(400, 422, 503),
    operation_id="builds_openings",
    security=[ANONYMOUS, SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_build_openings(
    build_queries: BuildQueries,
    caller: CurrentCaller,
    filters: BuildFilters,
) -> list[OpeningChoice]:
    """Suggest door openings for the approved builds these filters list, each with its build count.

    The suggestions are a fixed list of common sizes and patterns, such as 3x3 and nx(n+1); those
    without builds are left out. Pass a suggestion's expression as opening to /v1/builds to list it.
    """
    return list(await build_queries.opening_choices(filters))


@get(
    "/creators",
    responses=responses(400, 422, 503),
    operation_id="builds_creators",
    security=[ANONYMOUS, SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_build_creators(
    build_queries: BuildQueries,
    caller: CurrentCaller,
    door_opening: DoorOpening,
    filters: BuildFilters,
) -> list[CreatorChoice]:
    """List every creator credited on the approved builds these filters list, by name.

    creator_name_id is ignored, so the list still offers the alternatives to a chosen creator.
    """
    return list(await build_queries.creator_choices(replace(filters, door_opening=door_opening)))


@get(
    "/",
    responses=responses(400, 401, 403, 422, 503),
    response_class=ListResponse,
    operation_id="builds_list",
    security=[ANONYMOUS, SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_builds(
    build_queries: BuildQueries,
    permissions: Permissions,
    caller: CurrentCaller,
    door_opening: DoorOpening,
    filters: BuildFilters,
    status: FromQuery[list[BuildStatusFilter] | None] = None,
    unattributed: FromQuery[bool] = False,
    submitted_by: FromQuery[Literal["me"] | None] = None,
    sort: FromQuery[BuildListSort] = BuildListSort.ID,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
) -> Response[Page[PublicBuildSummary]]:
    """List builds in a named order, approved ones unless another status is selected.

    Tag and restriction selections default to all, the others to any. Under restriction_match any and all, a stronger
    tier of a chosen restriction also matches; exact without restriction_slug keeps unrestricted builds. An opening
    keeps only doors. creator_id and creator_name_id select builds with a
    matching credit in any role; together, both must match the same credit. unattributed keeps only
    credits under creator_name_id that no public profile owns. With submitted_by=me the caller sees their own builds in every status;
    other unpublished listings require build.submission.view_pending permission. The q parameter accepts the build search query language and reads text it rejects as plain words.
    """
    statuses, submitter_id, filters = await build_listing(
        permissions,
        caller,
        door_opening,
        filters,
        status,
        submitted_by,
        unattributed=unattributed,
    )
    page = await build_queries.list_summaries(
        statuses=statuses,
        submitter_account_id=submitter_id,
        filters=filters,
        sort=sort,
        selector=resolve_selector(offset=offset, cursor=cursor),
        page_size=page_size,
    )
    personal = submitter_id is not None or statuses != frozenset({BuildStatus.APPROVED})
    return ListResponse(
        Page[PublicBuildSummary].from_domain(page),
        headers={"Cache-Control": "no-store"} if personal else None,
    )


async def _require_pending_view(permissions: PermissionService, caller: Caller) -> None:
    """Require permission to view unpublished submissions, including credential restrictions."""
    await caller.require(permissions, BUILD_SUBMISSION_VIEW_PENDING)


def build_etag(build: Build) -> str:
    """Return the strong validator for one persisted build revision."""
    # ORM identity columns may still be None before flush.
    if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
        msg = "Cannot create an ETag for an unpersisted build."
        raise ValueError(msg)
    return revision_etag(Revision(EditTarget.build(build.id), build.revision))


@post(
    "/{build_id:int}/compatibility-reports",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    operation_id="builds_report_compatibility",
    before_request=reserve_idempotent_before_request,
    guards=[requires(REPORT_SUBMIT)],
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only(), scopes=(REPORT_SUBMIT.name,)),
)
async def report_compatibility(
    build_id: FromPath[int], data: JSONBody[CompatibilityReportRequest], application: Application, caller: CurrentCaller
) -> CompatibilityReportResult:
    """Report that a build works or fails on a release.

    Maintainers' and moderators' results count at once; other members' wait for confirmation.
    """
    counted = await application.build_compatibility.report(build_id, data.version, compatible=data.compatible)
    return CompatibilityReportResult(counted=counted)


@get(
    "/{build_id:int}/version-results",
    responses=responses(404),
    operation_id="builds_pending_version_results",
    security=[ANONYMOUS, WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def pending_version_results(
    build_id: FromPath[int], application: Application, caller: CurrentCaller
) -> VersionResults:
    """Members' unconfirmed results on a build, per release."""
    results = await application.build_compatibility.list_pending(build_id)
    return VersionResults(
        pending=[PendingVersionResultsView.model_validate(result) for result in results],
        can_decide=caller.account_id is not None and await application.build_compatibility.may_settle_reports(build_id),
    )


@post(
    "/{build_id:int}/version-results/decide",
    status_code=204,
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    operation_id="builds_decide_version_results",
    before_request=reserve_idempotent_before_request,
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
)
async def decide_version_results(
    build_id: FromPath[int], data: JSONBody[VersionResultDecision], application: Application, caller: CurrentCaller
) -> None:
    """Confirm or reject members' results on a release of a build you maintain or moderate."""
    caller.require_account_id()
    await application.build_compatibility.settle_reports(build_id, data.version, compatible=data.compatible)


@get(
    "/{build_id:int}/requested-changes",
    responses=responses(401, 404, 503),
    operation_id="builds_requested_changes_get",
    security=[WEB],
    opt=contract(cli=transport_only()),
)
@private_response
async def get_requested_changes(build_id: FromPath[int], application: Application) -> TimelineEntry | None:
    """The changes staff asked for on a new build while they stand; null otherwise.

    Its maintainers and staff who may discuss it can read this.
    """
    return await application.conversations.requested_changes(build_id)


router = Router(
    dependencies={
        "build_queries": Provide(get_build_queries, sync_to_thread=False),
        "permissions": Provide(get_permissions, sync_to_thread=False),
        "filters": Provide(build_filters, sync_to_thread=False),
        "door_opening": Provide(door_opening_filter, sync_to_thread=False),
        "measurements": Provide(measurement_bounds, sync_to_thread=False),
    },
    path="/builds",
    tags=["builds"],
    route_handlers=[
        build_records,
        compare_builds,
        export_builds,
        edit_build,
        change_build_category,
        get_build,
        get_build_summary,
        check_build_opening,
        list_similar_builds,
        get_build_form,
        get_build_history,
        get_build_media,
        get_mirrored_image,
        get_thumbnail,
        get_retained_thumbnail,
        list_build_openings,
        list_build_creators,
        list_build_tag_choices,
        review_door_expansion,
        list_builds,
        report_compatibility,
        pending_version_results,
        decide_version_results,
        get_requested_changes,
    ],
)
