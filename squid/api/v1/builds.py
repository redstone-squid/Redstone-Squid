"""Build read and write routes."""

import re
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from litestar import Request, Response, Router, get, patch, post
from litestar.datastructures import ResponseHeader
from litestar.di import NamedDependency, Provide
from litestar.exceptions import ValidationException
from litestar.openapi.datastructures import ResponseSpec
from litestar.params import FromPath, FromQuery, HeaderParameter, JSONBody
from litestar.response import File
from msgspec import Meta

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
from squid.api.media_files import media_file
from squid.api.pagination import (
    CursorParam,
    ListResponse,
    OffsetParam,
    Page,
    PageSizeParam,
    resolve_selector,
)
from squid.api.revisions import EDIT_ETAG, InvalidRevisionError
from squid.api.security import Caller, requires
from squid.api.v1.browser_views import BrowserViews
from squid.api.v1.schemas.builds import (
    BuildChanges,
    BuildDetail,
    BuildStatusFilter,
    CompatibilityReportRequest,
    CompatibilityReportResult,
    DoorOpening,
    PendingVersionResultsView,
    VersionResultDecision,
    VersionResults,
    door_opening_filter,
)
from squid.api.v1.schemas.submissions import FormManifestResponse, SavedBuildFormResponse
from squid.core.actors import ActingContext
from squid.core.builds.application import (
    BuildListSort,
    PublicBuildSummary,
)
from squid.core.builds.application.edit_answers import BuildAnswers
from squid.core.builds.application.edits import BUILD_EDIT, build_target
from squid.core.builds.domain import BuildCategory, BuildListFilters, BuildStatus, DoorOpeningFilter, OpeningChoice
from squid.core.builds.errors import (
    BuildNotFoundError,
    BuildRevisionRequiredError,
)
from squid.core.builds.history import PublicBuildRevision
from squid.core.builds.models import Build
from squid.core.edits.domain import EditCommand, EditValues, LatestRevision, Revision
from squid.core.exports import ExportFormat
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_SUBMIT,
)

UserWriter = CurrentCaller
_BUILD_ETAG = re.compile(r'^"build-(?P<build_id>[1-9][0-9]*)-r(?P<revision>[1-9][0-9]*)"$')


@patch(
    "/{build_id:int}",
    responses={
        **responses(400, 401, 403, 404, 409, 412, 422, 503),
        202: ResponseSpec(
            BuildDetail, description="The edit was submitted for review. Build-Edit-Vote contains the vote ID."
        ),
    },
    before_request=reserve_edit_before_request,
    guards=[requires(BUILD_SUBMISSION_CREATE)],
    dependencies={"operation_id": Provide(edit_operation_id, sync_to_thread=False)},
    operation_id="builds_update",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
)
async def edit_build(
    build_id: FromPath[int],
    data: JSONBody[BuildChanges],
    application: Application,
    caller: UserWriter,
    operation_id: NamedDependency[UUID],
    if_match: Annotated[str | None, HeaderParameter(name="If-Match")] = None,
) -> Response[BuildDetail]:
    """Apply a permitted build edit or submit it for review."""
    caller.require_account_id()
    context = caller.context()
    result = await application.edits.execute(
        EditCommand(
            BUILD_EDIT,
            (
                LatestRevision(build_target(build_id))
                if if_match is None
                else Revision(build_target(build_id), _expected_revision(build_id, if_match)),
            ),
            EditValues.of(data.document()),
            operation_id,
        ),
        context=context,
    )
    build = await application.builds.get(build_id, context=context)
    if build is None:
        raise BuildNotFoundError(build_id)
    detail = BuildDetail.from_domain(build, await application.public_records.build_titles(build_id, context=context))
    headers = {"ETag": build_etag(build)}
    if result.outcome.review_vote_id is not None:
        headers["Build-Edit-Vote"] = str(result.outcome.review_vote_id)
        return Response(detail, status_code=202, headers=headers)
    return Response(detail, headers=headers)


async def build_listing(
    permissions: Permissions,
    caller: CurrentCaller,
    door_opening: DoorOpeningFilter,
    status: FromQuery[list[BuildStatusFilter] | None] = None,
    category: FromQuery[list[BuildCategory] | None] = None,
    version_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    account_id: FromQuery[list[UUID] | None] = None,
    creator_name_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    submitted_by: FromQuery[list[Literal["me"]] | None] = None,
    *,
    unattributed: bool = False,
) -> tuple[frozenset[BuildStatus], int | None, BuildListFilters]:
    if unattributed and not creator_name_id:
        detail = "unattributed needs creator_name_id."
        raise ValidationException(detail)
    submitter_id = caller.require_account_id() if submitted_by is not None else None
    if status:
        requested = frozenset(item.to_domain() for item in status)
        statuses = requested if len(requested) == 1 else frozenset()
    else:
        statuses = frozenset(BuildStatus) if submitter_id is not None else frozenset({BuildStatus.APPROVED})
    if statuses != {BuildStatus.APPROVED} and submitter_id is None:
        await _require_pending_view(permissions, caller)
    return (
        statuses,
        submitter_id,
        BuildListFilters(
            tuple(dict.fromkeys(category or ())),
            tuple(dict.fromkeys(version_id or ())),
            tag_ids=tuple(dict.fromkeys(tag_id or ())),
            tag_slugs=tuple(dict.fromkeys(tag_slug or ())),
            public_account_ids=tuple(dict.fromkeys(account_id or ())),
            creator_name_ids=tuple(dict.fromkeys(creator_name_id or ())),
            unattributed=unattributed,
            door_opening=door_opening,
        ),
    )


@get(
    "/export",
    operation_id="builds_export",
    responses=responses(400, 401, 403, 422, 503),
    security=[ANONYMOUS, SERVICE, WEB, DEVICE],
    opt={**contract(cli=transport_only()), "responses": export_contract()},
    media_type="application/octet-stream",
)
async def export_builds(
    application: Application,
    caller: CurrentCaller,
    permissions: Permissions,
    door_opening: DoorOpening,
    status: FromQuery[list[BuildStatusFilter] | None] = None,
    category: FromQuery[list[BuildCategory] | None] = None,
    version_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    account_id: FromQuery[list[UUID] | None] = None,
    creator_name_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    unattributed: FromQuery[bool] = False,
    submitted_by: FromQuery[list[Literal["me"]] | None] = None,
    sort: FromQuery[BuildListSort] = BuildListSort.ID,
    file_format: FormatParam = ExportFormat.JSON,
) -> Response[bytes]:
    """Download all matching builds results in display order."""
    statuses, submitter_id, filters = await build_listing(
        permissions,
        caller,
        door_opening,
        status,
        category,
        version_id,
        tag_id,
        tag_slug,
        account_id,
        creator_name_id,
        submitted_by,
        unattributed=unattributed,
    )
    download = await application.catalogue_exports.builds(
        file_format,
        statuses=statuses,
        submitter_account_id=submitter_id,
        filters=filters,
        sort=sort,
        context=caller.context(),
    )
    return export_response("builds", download)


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
    build = await build_queries.get_public(build_id, context=caller.context())
    detail = await BrowserViews(application, caller).build(build, request)
    return Response(detail, headers={"ETag": build_etag(build)})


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
    manifest = await application.submission_forms.edit_manifest(
        locale=locale_for_request(request), context=caller.context()
    )
    labels = {field.id: field.label for category in manifest.categories for field in manifest.fields_for(category.code)}
    history = await build_queries.public_history(
        build_id,
        labels,
        selector=resolve_selector(offset=offset, cursor=cursor, sort=sort),
        page_size=page_size,
        context=caller.context(),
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
    build = await build_queries.get_public(build_id, context=caller.context())
    manifest = await application.submission_forms.edit_manifest(
        locale=locale_for_request(request), context=caller.context()
    )
    saved = BuildAnswers.of(build)
    content = SavedBuildFormResponse.model_validate(
        {
            "revision": build.revision,
            "category": build.category.value.lower(),
            "manifest": FormManifestResponse.from_domain(manifest),
            "answers": saved.answers,
            "unresolved": saved.unresolved,
        }
    )
    return Response(content, headers={"ETag": build_etag(build)})


@get(
    "/{build_id:int}/images/{mirror_id:uuid}",
    responses=responses(404),
    operation_id="build_mirrored_image_get",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    media_type="application/octet-stream",
)
async def get_mirrored_image(
    build_id: FromPath[int], mirror_id: FromPath[UUID], application: Application
) -> Response[bytes]:
    """Serve the saved image while its build and source link are public."""
    media = application.published_build_media
    result = await media.mirror_content(build_id, mirror_id, context=ActingContext.current()) if media else None
    if result is None:
        raise BuildNotFoundError(build_id)
    mime, content = result
    return Response(
        content, media_type=mime, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    )


@get(
    "/{build_id:int}/images/{mirror_id:uuid}/thumbnail",
    responses=responses(404),
    operation_id="build_thumbnail_get",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    media_type="image/webp",
)
async def get_thumbnail(
    build_id: FromPath[int],
    mirror_id: FromPath[UUID],
    application: Application,
    size: FromQuery[Literal["square", "medium"]] = "square",
) -> Response[bytes]:
    """Serve a WebP preview of a public build link."""
    media = application.published_build_media
    content = (
        await media.thumbnail_content(build_id, mirror_id, medium=size == "medium", context=ActingContext.current())
        if media
        else None
    )
    return _thumbnail_response(build_id, content)


@get(
    "/{build_id:int}/media/{upload_id:uuid}/thumbnail",
    responses=responses(404),
    operation_id="build_retained_thumbnail_get",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    media_type="image/webp",
)
async def get_retained_thumbnail(
    build_id: FromPath[int],
    upload_id: FromPath[UUID],
    application: Application,
    size: FromQuery[Literal["square", "medium"]] = "square",
) -> Response[bytes]:
    """Serve a WebP preview of a retained image on an approved build."""
    media = application.published_build_media
    content = (
        await media.retained_preview_content(
            build_id, upload_id, medium=size == "medium", context=ActingContext.current()
        )
        if media
        else None
    )
    return _thumbnail_response(build_id, content)


def _thumbnail_response(build_id: int, content: bytes | None) -> Response[bytes]:
    if content is None:
        raise BuildNotFoundError(build_id)
    return Response(
        content,
        media_type="image/webp",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=300"},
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
    context = caller.context()
    outputs = await media.outputs(build_id, upload_id=upload_id, context=context) if media else []
    if media is not None and not outputs and await build_queries.get_access(build_id, context=context) is not None:
        outputs = await media.outputs(build_id, upload_id=upload_id, context=context, unreviewed=True)
    if media is None or not outputs:
        raise BuildNotFoundError(build_id)
    artifact = outputs[0]

    async def fetch(path: Path) -> str:
        downloaded = await media.artifacts.get_path(artifact.object_key, path, max_bytes=artifact.byte_size)
        if downloaded is None or downloaded.byte_size != artifact.byte_size or downloaded.sha256 != artifact.sha256:
            raise BuildNotFoundError(build_id)
        return artifact.content_type

    return await media_file(fetch)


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
    category: FromQuery[list[BuildCategory] | None] = None,
    version_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    account_id: FromQuery[list[UUID] | None] = None,
    creator_name_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
) -> list[OpeningChoice]:
    """Suggest door openings for the approved builds these filters list, each with its build count.

    The common sizes come first, smallest first, then patterns such as nxn and nx(n+1). Pass a
    suggestion's expression as opening to /v1/builds to list it. Suggestions without builds are
    left out.
    """
    filters = BuildListFilters(
        tuple(dict.fromkeys(category or ())),
        tuple(dict.fromkeys(version_id or ())),
        tag_ids=tuple(dict.fromkeys(tag_id or ())),
        tag_slugs=tuple(dict.fromkeys(tag_slug or ())),
        public_account_ids=tuple(dict.fromkeys(account_id or ())),
        creator_name_ids=tuple(dict.fromkeys(creator_name_id or ())),
    )
    return list(await build_queries.opening_choices(filters, context=caller.context()))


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
    status: FromQuery[list[BuildStatusFilter] | None] = None,
    category: FromQuery[list[BuildCategory] | None] = None,
    version_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    account_id: FromQuery[list[UUID] | None] = None,
    creator_name_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    unattributed: FromQuery[bool] = False,
    submitted_by: FromQuery[list[Literal["me"]] | None] = None,
    sort: FromQuery[BuildListSort] = BuildListSort.ID,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
) -> Response[Page[PublicBuildSummary]]:
    """List builds in a named order, approved ones unless another status is selected.

    Every tag_id and tag_slug must match. An opening keeps only doors. account_id and creator_name_id select builds with a
    matching credit in any role; together, both must match the same credit. unattributed keeps only
    credits under creator_name_id that no public profile owns. With submitted_by=me the caller sees their own builds in every status;
    other unpublished listings require build.submission.view_pending permission. Text search
    lives at /v1/search.
    """
    statuses, submitter_id, filters = await build_listing(
        permissions,
        caller,
        door_opening,
        status,
        category,
        version_id,
        tag_id,
        tag_slug,
        account_id,
        creator_name_id,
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
        context=caller.context(),
    )
    personal = submitter_id is not None or statuses != {BuildStatus.APPROVED}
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
    return f'"build-{build.id}-r{build.revision}"'


def _expected_revision(build_id: int, if_match: str | None) -> int:
    """Read the revision from a single strong build ETag.

    Missing If-Match raises BuildRevisionRequiredError. A malformed tag or a tag
    for another build raises InvalidRevisionError.
    """
    if if_match is None:
        raise BuildRevisionRequiredError(build_id)
    match = _BUILD_ETAG.fullmatch(if_match.strip())
    if match is None or int(match.group("build_id")) != build_id:
        raise InvalidRevisionError
    return int(match.group("revision"))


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
    counted = await application.builds.report_compatibility(
        build_id, data.version, compatible=data.compatible, context=caller.context()
    )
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
    context = caller.context()
    results = await application.builds.pending_version_results(build_id, context=context)
    return VersionResults(
        pending=[PendingVersionResultsView.model_validate(result) for result in results],
        can_decide=caller.account_id is not None
        and await application.builds.may_settle_version_results(build_id, context=context),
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
    await application.builds.settle_version_results(
        build_id, data.version, compatible=data.compatible, context=caller.context()
    )


router = Router(
    dependencies={
        "build_queries": Provide(get_build_queries, sync_to_thread=False),
        "permissions": Provide(get_permissions, sync_to_thread=False),
        "door_opening": Provide(door_opening_filter, sync_to_thread=False),
    },
    path="/builds",
    tags=["builds"],
    route_handlers=[
        export_builds,
        edit_build,
        get_build,
        get_build_form,
        get_build_history,
        get_build_media,
        get_mirrored_image,
        get_thumbnail,
        get_retained_thumbnail,
        list_build_openings,
        list_builds,
        report_compatibility,
        pending_version_results,
        decide_version_results,
    ],
)
