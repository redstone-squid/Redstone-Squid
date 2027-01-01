"""Submission form and draft routes.

The form manifest describes fields and constraints; whether they become a
Discord modal, an HTML form, or a CLI prompt is the client's decision. A draft
stores answers against a particular manifest revision. Submitting it either
reports required corrections or processing waits, or starts a durable
finalization attempt that produces a build.
"""

from dataclasses import replace
from time import monotonic, time
from typing import Annotated, Literal, Protocol
from uuid import UUID

from litestar import Request, Response, Router, delete, get, post
from litestar import status_codes as status
from litestar.di import NamedDependency, Provide
from litestar.openapi.datastructures import ResponseSpec
from litestar.params import (
    FromPath,
    FromQuery,
    HeaderParameter,
    JSONBody,
    PathParameter,
    QueryParameter,
    SkipValidation,
)
from litestar.serialization import encode_json
from pydantic import BaseModel, Field

from squid.api.conditional import validate_representation
from squid.api.contract import (
    ANONYMOUS,
    DEVICE,
    MINECRAFT,
    WEB,
    WEB_WRITE,
    browser_only,
    cli_command,
    contract,
    transport_only,
)
from squid.api.dependencies import Application, DraftAttachments, get_draft_attachments
from squid.api.errors import responses
from squid.api.i18n import locale_for_request
from squid.api.idempotency import (
    edit_operation_id,
    reserve_edit_before_request,
    reserve_edit_request,
    reserve_idempotent_before_request,
    reserve_idempotent_request,
)
from squid.api.pagination import (
    CursorParam,
    OffsetParam,
    Page,
    PageSizeParam,
    resolve_selector,
)
from squid.api.private_responses import private_response
from squid.api.revisions import EDIT_ETAG, InvalidRevisionError, expected_revision, revision_etag
from squid.api.security import Caller, current_caller
from squid.api.v1.browser_views import BrowserViews, SubmissionView
from squid.api.v1.schemas.builds import BuildDetail, BuildMedia
from squid.api.v1.schemas.submission_media import DraftMediaLimitsResponse, DraftMediaResponse
from squid.api.v1.schemas.submissions import (
    DraftCategoryRequest,
    DraftChangeRequest,
    DraftChangeResponse,
    DraftCreateRequest,
    DraftDuplicateRequest,
    DraftEditorRequest,
    DraftEditorsResponse,
    DraftListResponse,
    DraftPreparationResponse,
    DraftRebaseRequest,
    DraftSubmitRequest,
    DraftSummaryResponse,
    EditDraftResponse,
    FormManifestResponse,
    FormOptionSetResponse,
    StoredDraftResponse,
    SubmissionAttemptResponse,
)
from squid.core.actors import ActingContext
from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.form import FormManifest, FormProgress, SubmissionOrigin
from squid.core.conversations.domain import MESSAGE_LIMIT, ConversationTimeline, EntryKind
from squid.core.conversations.reasons import ReasonChoice
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditTarget, Revision
from squid.core.errors import AuthenticationError, AuthorizationError, NotFoundError, ValidationError
from squid.core.observability import record_histogram
from squid.core.pagination import FIRST_PAGE, ChronologicalSort, PageSelector
from squid.core.pagination import Page as ResultPage
from squid.core.records.application.preview import RecordPreview
from squid.core.records.domain.holdings import BuildHoldings
from squid.core.submissions.application import (
    DraftPreparationSnapshot,
    FinalizationJobSnapshot,
    FormOptionSet,
    StoredDraft,
    SubmissionRequestResult,
)
from squid.core.submissions.application.decisions import Decision
from squid.core.submissions.application.edits import change_command
from squid.core.submissions.application.finalization import DraftEditor
from squid.core.submissions.application.intake import SubmissionAttachmentIntake
from squid.core.submissions.application.reviews import (
    ACTIVE_SUBMISSIONS,
    COMPLETED_SUBMISSIONS,
    SubmissionDetail,
    SubmissionListFilters,
    SubmissionStatus,
    SubmissionSummary,
)
from squid.core.submissions.domain.build_edit import DraftEditResult, EditFileSelection


class SubmissionFormReader(Protocol):
    """Form reads needed by the HTTP transport."""

    async def manifest(self, *, locale: str | None) -> FormManifest: ...

    async def manifest_revision(self, schema_id: str, revision: int, *, locale: str | None) -> FormManifest | None: ...

    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet: ...


class SubmissionDraftCommands(Protocol):
    """Account-owned draft operations needed by the HTTP transport."""

    async def compose(
        self,
        *,
        owner_account_id: int,
        category: str,
        origin: SubmissionOrigin,
        client_capabilities: frozenset[str],
        locale: str | None,
        source_installation_id: UUID | None = None,
        draft_id: UUID | None = None,
    ) -> StoredDraft: ...

    async def create(self, draft: StoredDraft) -> StoredDraft: ...

    async def capacity(self) -> tuple[int, bool]: ...

    async def list_active(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> ResultPage[StoredDraft]: ...

    async def attention_inbox(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> ResultPage[StoredDraft]: ...

    async def get_accessible(self, draft_id: UUID) -> StoredDraft: ...

    async def progress(self, draft: StoredDraft) -> FormProgress | None: ...

    async def change_category(self, draft_id: UUID, category: str, *, base_revision: int) -> StoredDraft: ...

    async def delete(self, draft_id: UUID) -> None: ...

    async def add_editor(self, draft_id: UUID, account_id: int) -> StoredDraft: ...

    async def remove_editor(self, draft_id: UUID, account_id: int) -> StoredDraft: ...


class SubmissionFinalizationCommands(Protocol):
    """Owner-scoped finalization operations needed by the HTTP transport."""

    @property
    def editor(self) -> DraftEditor | None: ...

    async def submit(
        self,
        draft_id: UUID,
        *,
        locale: str | None,
        expected_revision: int | None = None,
        comment: str | None = None,
        files: EditFileSelection | None = None,
    ) -> SubmissionRequestResult | DraftEditResult: ...

    async def status(self, draft_id: UUID) -> SubmissionRequestResult | DraftEditResult | None: ...

    async def attempt(self, draft_id: UUID, attempt_id: UUID) -> FinalizationJobSnapshot | None: ...

    async def attempts(
        self, draft_id: UUID, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> ResultPage[FinalizationJobSnapshot]: ...


class SubmissionApiApplication(Protocol):
    """Narrow application consumed by this router."""

    edits: EditRunner
    submission_forms: SubmissionFormReader
    submission_drafts: SubmissionDraftCommands
    submission_finalization: SubmissionFinalizationCommands


SubmissionApplication = NamedDependency[SkipValidation[SubmissionApiApplication]]
"""The request's application, narrowed so this router does not depend on the global runtime type."""


def get_submission_forms(application: SubmissionApplication) -> SubmissionFormReader:
    return application.submission_forms


def get_submission_edits(application: SubmissionApplication) -> EditRunner:
    return application.edits


def get_submission_drafts(application: SubmissionApplication) -> SubmissionDraftCommands:
    return application.submission_drafts


def get_submission_finalization(application: SubmissionApplication) -> SubmissionFinalizationCommands:
    return application.submission_finalization


def get_submission_intake(application: Application) -> SubmissionAttachmentIntake:
    return application.submission_intake


class SubmissionFinalizationNotFoundError(NotFoundError):
    """The owned draft has not been submitted for finalization yet."""

    default_message = "This draft has not been submitted yet."
    default_title = "Submission not started"
    default_resource = "submission_finalization"


class SubmissionFormRevisionNotFoundError(NotFoundError):
    """The requested immutable form revision is not available from this deployment."""

    default_message = "This submission form revision is not available."
    default_title = "Submission form revision not found"
    default_resource = "submission_form_revision"


async def authenticated_submission_context(caller: NamedDependency[SkipValidation[Caller]]) -> ActingContext:
    """Require a current human or player-bound account for draft access."""
    _submission_origin(caller)
    return caller.context()


async def authenticated_submission_caller(request: Request) -> Caller:
    """Resolve submission origin without trusting a request-body origin."""
    caller = await current_caller(request)
    _submission_origin(caller)
    return caller


def _submission_origin(caller: Caller) -> SubmissionOrigin:
    """Derive submission origin from authenticated credentials.

    Only browser, CLI, and Minecraft player credentials may submit. CLI and
    Minecraft identities must include the identifiers required for their origin;
    a Paper player also needs an installation ID.
    """
    if caller.account_id is None or caller.kind not in {"account", "cli", "minecraft_player"}:
        raise AuthenticationError
    if caller.kind == "account":
        origin = SubmissionOrigin.WEB
    elif caller.kind == "cli":
        if caller.cli_device_id is None or caller.cli_session_id is None:
            raise AuthenticationError
        origin = SubmissionOrigin.CLI
    elif caller.minecraft_origin is not None:
        origin = SubmissionOrigin(caller.minecraft_origin)
    else:
        raise AuthenticationError
    if caller.kind == "minecraft_player":
        if caller.java_uuid is None or caller.grant_id is None:
            raise AuthenticationError
        if (origin is SubmissionOrigin.PAPER) != (caller.installation_id is not None):
            raise AuthenticationError
    return origin


Forms = NamedDependency[SkipValidation[SubmissionFormReader]]
Drafts = NamedDependency[SkipValidation[SubmissionDraftCommands]]
Finalization = NamedDependency[SkipValidation[SubmissionFinalizationCommands]]
SubmissionContext = NamedDependency[SkipValidation[ActingContext]]
SubmissionCaller = NamedDependency[SkipValidation[Caller]]
OptionSource = Annotated[str, PathParameter(pattern="^[a-z][a-z0-9_]{0,63}$")]
Category = Annotated[str, QueryParameter(pattern="^[a-z][a-z0-9_]{0,63}$")]
SchemaId = Annotated[str, PathParameter(pattern="^[a-z][a-z0-9_.-]{0,95}$")]


_DRAFT_CREATE_LINKS = {
    "GetCreatedDraft": {
        "operationId": "submission_draft_get",
        "parameters": {"draft_id": "$response.body#/id"},
    },
    "ChangeCreatedDraft": {
        "operationId": "submission_draft_change",
        "parameters": {"draft_id": "$response.body#/id"},
    },
    "FinalizeCreatedDraft": {
        "operationId": "submission_finalization_start",
        "parameters": {"draft_id": "$response.body#/id"},
    },
    "DeleteCreatedDraft": {
        "operationId": "submission_draft_delete",
        "parameters": {"draft_id": "$response.body#/id"},
    },
}
_DRAFT_CHANGE_LINKS = {
    "ChangeDraftAgain": {
        "operationId": "submission_draft_change",
        "parameters": {"draft_id": "$response.body#/draft/id"},
    },
    "FinalizeChangedDraft": {
        "operationId": "submission_finalization_start",
        "parameters": {"draft_id": "$response.body#/draft/id"},
    },
}
_DRAFT_SUBMIT_LINKS = {
    "GetFinalization": {
        "operationId": "submission_finalization_get",
        "parameters": {"draft_id": "$response.body#/draft_id"},
    },
    "DeleteFinalizedDraft": {
        "operationId": "submission_draft_delete",
        "parameters": {"draft_id": "$response.body#/draft_id"},
    },
}
_DRAFT_DELETE_LINKS = {
    "UseAfterDeletedDraft": {
        "operationId": "submission_draft_get",
        "parameters": {"draft_id": "$request.path.draft_id"},
        "description": "Use-after-free check for a deleted draft identifier.",
    },
}


@get(
    "/inbox",
    responses=responses(401, 403, 422, 503),
    operation_id="submission_correction_inbox",
    security=[WEB, DEVICE, MINECRAFT],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def list_correction_inbox(
    drafts: Drafts,
    context: SubmissionContext,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.OLDEST,
    cursor: CursorParam = None,
) -> Page[DraftSummaryResponse]:
    """List drafts needing staff correction oldest first, excluding attachment processing waits."""
    page = await drafts.attention_inbox(
        selector=resolve_selector(offset=offset, cursor=cursor, sort=sort), page_size=page_size
    )
    progress = {draft.snapshot.id: await drafts.progress(draft) for draft in page.items}
    account_id = context.effective.require_account_id()
    return Page[DraftSummaryResponse].from_domain(
        page, lambda draft: DraftSummaryResponse.from_domain(draft, progress[draft.snapshot.id], account_id)
    )


@get(
    "/drafts",
    responses=responses(401, 403, 503),
    operation_id="submission_drafts_list",
    security=[WEB, DEVICE, MINECRAFT],
    opt=contract(
        cli=cli_command("draft.list", features=("submission-drafts",), interaction="direct"),
    ),
    status_code=200,
    dependencies={
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def list_drafts(drafts: Drafts, context: SubmissionContext, offset: OffsetParam = None) -> DraftListResponse:
    """Return at most ten compact active drafts the signed-in account owns or edits."""
    active = await drafts.list_active(selector=resolve_selector(offset=offset, cursor=None), page_size=10)
    account_id = context.effective.require_account_id()
    limit, can_create = await drafts.capacity()
    return DraftListResponse(
        total=active.total,
        limit=limit,
        can_create=can_create,
        drafts=[
            DraftSummaryResponse.from_domain(draft, await drafts.progress(draft), account_id) for draft in active.items
        ],
    )


@get(
    "/form/current",
    responses=responses(503),
    operation_id="submission_form_current",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={"forms": Provide(get_submission_forms, sync_to_thread=False)},
)
async def current_form(request: Request, forms: Forms, caller: SubmissionCaller) -> FormManifestResponse:
    """Return the localized form and protocol bounds authored by this server."""
    manifest = await forms.manifest(locale=locale_for_request(request))
    return FormManifestResponse.from_domain(manifest)


@get(
    "/form/schemas/{schema_id:str}/revisions/{revision:str}",
    responses=responses(404, 422, 503),
    operation_id="submission_form_revision_get",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={"forms": Provide(get_submission_forms, sync_to_thread=False)},
)
async def pinned_form(
    schema_id: SchemaId,
    revision: Annotated[int, PathParameter(ge=1)],
    request: Request,
    forms: Forms,
    caller: SubmissionCaller,
) -> FormManifestResponse:
    """Return an exact immutable schema revision retained for an unexpired draft."""
    manifest = await forms.manifest_revision(schema_id, revision, locale=locale_for_request(request))
    if manifest is None:
        raise SubmissionFormRevisionNotFoundError
    return FormManifestResponse.from_domain(manifest)


@get(
    "/form/options/{source:str}",
    responses=responses(400, 404, 422, 503),
    operation_id="submission_form_options_get",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={"forms": Provide(get_submission_forms, sync_to_thread=False)},
)
async def form_options(
    source: OptionSource,
    category: Category,
    request: Request,
    forms: Forms,
    caller: SubmissionCaller,
    version_compatibility: FromQuery[str | None] = None,
) -> FormOptionSetResponse:
    """Return one revisioned dynamic option source for a build category."""
    option_set = await forms.options(source, category, locale=locale_for_request(request))
    return FormOptionSetResponse.from_domain(option_set.for_editions(BuildEditions.of_release(version_compatibility)))


@post(
    "/drafts",
    status_code=status.HTTP_201_CREATED,
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="submission_draft_create",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=contract(
        cli=cli_command("draft.create", features=("submission-drafts",), interaction="direct"),
        links={"201": _DRAFT_CREATE_LINKS},
    ),
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "caller": Provide(authenticated_submission_caller),
    },
)
@private_response
async def create_draft(
    data: JSONBody[DraftCreateRequest],
    request: Request,
    drafts: Drafts,
    finalization: Finalization,
    caller: SubmissionCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[StoredDraftResponse]:
    """Create a submission draft or prefill an edit draft from a source build."""
    origin = _submission_origin(caller)
    if data.origin is not origin:
        raise AuthorizationError
    if (data.iteration_note is not None or data.split_revision is not None) and data.source_build_id is None:
        message = "An iteration or split requires a source build."
        raise ValidationError(message)
    if data.source_build_id is not None:
        editor = finalization.editor
        if origin is not SubmissionOrigin.WEB or editor is None:
            raise AuthorizationError
        draft = await editor.create(
            data.source_build_id,
            data.category,
            frozenset(data.client_capabilities),
            locale_for_request(request),
            iteration_note=data.iteration_note,
            split_revision=data.split_revision,
            draft_id=data.draft_id,
        )
    else:
        composed = await drafts.compose(
            owner_account_id=caller.require_account_id(),
            category=data.category,
            origin=origin,
            client_capabilities=frozenset(data.client_capabilities),
            locale=locale_for_request(request),
            source_installation_id=caller.installation_id,
            draft_id=data.draft_id,
        )
        draft = await drafts.create(composed)
    content = StoredDraftResponse.from_domain(draft, await drafts.progress(draft), caller.require_account_id())
    return Response(
        content,
        status_code=201,
        headers={"ETag": revision_etag(Revision(EditTarget.draft(content.id), content.revision))},
    )


@get(
    "/drafts/edits/{build_id:int}",
    responses=responses(401, 403, 404, 422, 503),
    operation_id="submission_draft_open_edit",
    security=[WEB],
    opt=contract(cli=browser_only()),
    status_code=200,
    dependencies={
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "attachments": Provide(get_draft_attachments),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def open_edit_draft(
    build_id: FromPath[int],
    request: Request,
    drafts: Drafts,
    finalization: Finalization,
    attachments: DraftAttachments,
    context: SubmissionContext,
    client_capabilities: FromQuery[list[str] | None] = None,
) -> EditDraftResponse:
    """Return the caller's edit draft of a build, or an unsaved one to start from.

    A pending build opens only for its maintainers and for staff who may edit it; others get 404.

    An unsaved draft is saved by creating a draft with its ID and the build as source.
    """
    editor = finalization.editor
    if editor is None:
        raise AuthorizationError
    draft, saved = await editor.open(build_id, frozenset(client_capabilities or ()), locale_for_request(request))
    content = StoredDraftResponse.from_domain(
        draft, await drafts.progress(draft), context.effective.require_account_id()
    )
    return EditDraftResponse(
        draft=content,
        saved=saved,
        media_limits=DraftMediaLimitsResponse.from_domain(attachments.limits, attachments.max_schematic_bytes),
    )


@get(
    "/drafts/{draft_id:uuid}/build-preview",
    responses=responses(401, 403, 404, 422, 503),
    operation_id="submission_draft_build_preview",
    security=[WEB],
    opt=contract(cli=browser_only()),
    status_code=200,
    dependencies={
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "attachments": Provide(get_draft_attachments),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def draft_build_preview(
    draft_id: FromPath[UUID],
    request: Request,
    finalization: Finalization,
    attachments: DraftAttachments,
    context: SubmissionContext,
    removed_media: FromQuery[list[UUID] | None] = None,
) -> BuildDetail:
    """Show the build page a draft would make, or for an edit draft, the edited build.

    The draft's finished uploads come first in `media`, with root-relative URLs that serve
    only callers who can open the draft. A new build has ID 0.
    """
    editor = finalization.editor
    if editor is None:
        raise AuthorizationError
    build = await editor.preview(draft_id, locale_for_request(request))
    detail = BuildDetail.from_domain(build, BuildHoldings())
    uploads = [
        media
        for snapshot in await attachments.list(draft_id)
        if (media := BuildMedia.from_draft(DraftMediaResponse.from_snapshot(snapshot))) is not None
    ]
    removed = set(removed_media or ())
    kept = [item for item in detail.media if item.upload_id not in removed]
    return replace(detail, media=[*uploads, *kept])


@get(
    "/drafts/{draft_id:uuid}",
    responses=responses(401, 403, 404, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="submission_draft_get",
    security=[WEB, DEVICE, MINECRAFT],
    opt=contract(
        cli=cli_command("draft.show", features=("submission-drafts",), interaction="direct"),
    ),
    status_code=200,
    dependencies={
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def get_draft(
    draft_id: FromPath[UUID], drafts: Drafts, context: SubmissionContext
) -> Response[StoredDraftResponse]:
    """Return a draft to its owner or an authorized correction editor."""
    response_headers: dict[str, str] = {}
    draft = await drafts.get_accessible(draft_id)
    response_headers["ETag"] = revision_etag(Revision(EditTarget.draft(draft_id), draft.snapshot.revision))
    content = StoredDraftResponse.from_domain(
        draft, await drafts.progress(draft), context.effective.require_account_id()
    )
    return Response(content=content, headers=response_headers, status_code=200)


@post(
    "/drafts/{draft_id:uuid}/changes",
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="submission_draft_change",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=contract(
        cli=cli_command("draft.change", features=("submission-drafts",), interaction="direct"),
        links={"200": _DRAFT_CHANGE_LINKS},
    ),
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_edit_request),
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
        "edits": Provide(get_submission_edits, sync_to_thread=False),
    },
)
@private_response
async def change_draft(
    draft_id: FromPath[UUID],
    data: JSONBody[DraftChangeRequest],
    drafts: Drafts,
    context: SubmissionContext,
    edits: NamedDependency[SkipValidation[EditRunner]],
    if_match: Annotated[
        str | None,
        HeaderParameter(
            name="If-Match",
            description="Optional draft ETag. Its revision must agree with base_revision in the change.",
        ),
    ] = None,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[DraftChangeResponse]:
    """Apply an owned draft change; an optional If-Match must agree with base_revision."""
    response_headers: dict[str, str] = {}
    command = change_command(draft_id, data.to_domain())
    if if_match is not None and expected_revision(EditTarget.draft(draft_id), if_match) != command.expected[0]:
        raise InvalidRevisionError
    result = await edits.execute(command)
    draft = await drafts.get_accessible(draft_id)
    response_headers["ETag"] = revision_etag(Revision(EditTarget.draft(draft_id), draft.snapshot.revision))
    return Response(
        content=DraftChangeResponse(
            draft=StoredDraftResponse.from_domain(
                draft, await drafts.progress(draft), context.effective.require_account_id()
            ),
            replayed=result.replayed,
        ),
        headers=response_headers,
        status_code=200,
    )


@post(
    "/drafts/{draft_id:uuid}/category",
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="submission_draft_change_category",
    security=[WEB_WRITE],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def change_draft_category(
    draft_id: FromPath[UUID],
    data: JSONBody[DraftCategoryRequest],
    drafts: Drafts,
    finalization: Finalization,
    context: SubmissionContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[StoredDraftResponse]:
    """Move a draft to another category, deleting the answers that category does not ask for.

    Submitting an edit draft in another category moves its build, or proposes the move for review.
    A draft for a new version of a published build keeps that build's category.
    """
    changes = drafts
    if (await drafts.get_accessible(draft_id)).edit_source is not None:
        changes = finalization.editor
        assert changes is not None
    draft = await changes.change_category(draft_id, data.category, base_revision=data.base_revision)
    content = StoredDraftResponse.from_domain(
        draft, await drafts.progress(draft), context.effective.require_account_id()
    )
    return Response(content, headers={"ETag": revision_etag(Revision(EditTarget.draft(content.id), content.revision))})


@post(
    "/drafts/{draft_id:uuid}/duplicate",
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="submission_draft_duplicate",
    security=[WEB_WRITE],
    opt=contract(cli=transport_only()),
    status_code=status.HTTP_201_CREATED,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "intake": Provide(get_submission_intake, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def duplicate_draft(
    draft_id: FromPath[UUID],
    data: JSONBody[DraftDuplicateRequest],
    request: Request,
    drafts: Drafts,
    intake: NamedDependency[SkipValidation[SubmissionAttachmentIntake]],
    context: SubmissionContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[StoredDraftResponse]:
    """Copy an owned draft, sharing its files, as the start of another build.

    The copy leaves out when the build was finished, the evidence for it, and the draft's editors. A draft that edits a published build cannot be copied.
    """
    draft = await intake.duplicate(
        draft_id, client_capabilities=frozenset(data.client_capabilities), locale=locale_for_request(request)
    )
    content = StoredDraftResponse.from_domain(
        draft, await drafts.progress(draft), context.effective.require_account_id()
    )
    return Response(
        content,
        status_code=201,
        headers={"ETag": revision_etag(Revision(EditTarget.draft(content.id), content.revision))},
    )


@post(
    "/drafts/{draft_id:uuid}/rebase",
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="submission_draft_rebase",
    security=[WEB_WRITE],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def rebase_draft(
    draft_id: FromPath[UUID],
    data: JSONBody[DraftRebaseRequest],
    drafts: Drafts,
    finalization: Finalization,
    context: SubmissionContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[StoredDraftResponse]:
    """Move a stale edit draft onto the build's latest revision after a 412.

    Changes to fields nobody else edited are kept; fields both sides changed take the
    build's latest value.
    """
    editor = finalization.editor
    if editor is None:
        raise AuthorizationError
    draft = await editor.rebase(draft_id, data.base_revision)
    content = StoredDraftResponse.from_domain(
        draft, await drafts.progress(draft), context.effective.require_account_id()
    )
    return Response(content, headers={"ETag": revision_etag(Revision(EditTarget.draft(content.id), content.revision))})


@post(
    "/drafts/{draft_id:uuid}/attempts",
    status_code=status.HTTP_202_ACCEPTED,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    operation_id="submission_finalization_start",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=contract(
        cli=cli_command("draft.submit", features=("submission-finalization",), interaction="direct"),
        links={"202": _DRAFT_SUBMIT_LINKS},
    ),
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def submit_draft(
    draft_id: FromPath[UUID],
    request: Request,
    finalization: Finalization,
    context: SubmissionContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
    data: JSONBody[DraftSubmitRequest | None] = None,
) -> SubmissionAttemptResponse | DraftPreparationResponse | DraftEditResult:
    """Validate a draft and request finalization.

    If files are still processing or fields need correction, return preparation
    state. Otherwise return the durable attempt that performs finalization.
    """
    snapshot = await finalization.submit(
        draft_id,
        locale=locale_for_request(request),
        expected_revision=data.base_revision if data else None,
        comment=data.comment if data else None,
        files=data.files if data else None,
    )
    if isinstance(snapshot, DraftEditResult):
        return snapshot
    if isinstance(snapshot, DraftPreparationSnapshot):
        return DraftPreparationResponse.from_domain(snapshot)
    return SubmissionAttemptResponse.from_domain(snapshot)


@get(
    "/drafts/{draft_id:uuid}/status",
    responses={
        **responses(401, 403, 404, 422, 503),
        200: ResponseSpec(
            SubmissionAttemptResponse | DraftPreparationResponse | DraftEditResult,
            generate_examples=False,
            description="Current finalization status.",
        ),
        304: ResponseSpec(None, description="Finalization status is unchanged."),
    },
    operation_id="submission_finalization_get",
    security=[WEB, DEVICE, MINECRAFT],
    opt=contract(
        cli=cli_command("draft.status", features=("submission-finalization",), interaction="direct"),
    ),
    status_code=200,
    dependencies={
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def get_draft_submission(
    request: Request,
    draft_id: FromPath[UUID],
    finalization: Finalization,
    context: SubmissionContext,
    if_none_match: Annotated[str | None, HeaderParameter(name="If-None-Match")] = None,
) -> Response[bytes]:
    """Return the current attempt or a conditional response after checking ownership."""
    started = monotonic()
    snapshot = await finalization.status(draft_id)
    if snapshot is None:
        raise SubmissionFinalizationNotFoundError
    if isinstance(snapshot, DraftEditResult):
        result = snapshot
    elif isinstance(snapshot, DraftPreparationSnapshot):
        result = DraftPreparationResponse.from_domain(snapshot)
    else:
        result = SubmissionAttemptResponse.from_domain(snapshot)
    body = encode_json(result if isinstance(result, DraftEditResult) else result.model_dump(mode="json"))
    etag, unchanged = validate_representation(request, body)
    headers = {"ETag": etag}
    record_histogram(
        "squid.submissions.status.read_seconds",
        monotonic() - started,
        attributes={"conditional": if_none_match is not None, "unchanged": unchanged},
    )
    if unchanged:
        return Response(status_code=304, content=b"", headers=headers)
    if if_none_match and isinstance(snapshot, FinalizationJobSnapshot) and snapshot.completed_at is not None:
        record_histogram(
            "squid.submissions.status.completion_observed_seconds",
            max(0.0, time() - snapshot.completed_at.to_stdlib().timestamp()),
        )
    return Response(content=body, headers=headers, media_type="application/json")


@get(
    "/drafts/{draft_id:uuid}/attempts",
    responses=responses(401, 403, 404, 409, 422, 503),
    operation_id="submission_attempts_list",
    security=[WEB, DEVICE, MINECRAFT],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def list_draft_attempts(
    draft_id: FromPath[UUID],
    finalization: Finalization,
    context: SubmissionContext,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
) -> Page[SubmissionAttemptResponse]:
    """List retained attempts newest first."""
    page = await finalization.attempts(
        draft_id, selector=resolve_selector(offset=offset, cursor=cursor, sort=sort), page_size=page_size
    )
    return Page[SubmissionAttemptResponse].from_domain(page, SubmissionAttemptResponse.from_domain)


@get(
    "/drafts/{draft_id:uuid}/attempts/{attempt_id:uuid}",
    responses=responses(401, 403, 404, 409, 422, 503),
    operation_id="submission_attempt_get",
    security=[WEB, DEVICE, MINECRAFT],
    opt=contract(cli=transport_only()),
    status_code=200,
    dependencies={
        "finalization": Provide(get_submission_finalization, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def get_draft_attempt(
    draft_id: FromPath[UUID], attempt_id: FromPath[UUID], finalization: Finalization, context: SubmissionContext
) -> SubmissionAttemptResponse:
    """Read one attempt without exposing execution credentials or its private payload."""
    snapshot = await finalization.attempt(draft_id, attempt_id)
    if snapshot is None:
        raise SubmissionFinalizationNotFoundError
    return SubmissionAttemptResponse.from_domain(snapshot)


@delete(
    "/drafts/{draft_id:uuid}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(401, 403, 404, 422, 503),
    operation_id="submission_draft_delete",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=contract(
        cli=cli_command("draft.delete", features=("submission-drafts",), interaction="direct"),
        links={"204": _DRAFT_DELETE_LINKS},
    ),
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def delete_draft(
    draft_id: FromPath[UUID],
    drafts: Drafts,
    context: SubmissionContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[None]:
    """Immediately delete a draft the caller owns, or an ingested draft staff discard."""
    await drafts.delete(draft_id)
    return Response(content=None, status_code=status.HTTP_204_NO_CONTENT)


@get(
    "/drafts/{draft_id:uuid}/editors",
    responses=responses(401, 403, 404, 409, 503),
    operation_id="submission_draft_editors_list",
    security=[WEB, DEVICE, MINECRAFT],
    opt=contract(cli=cli_command("draft.editors.list", features=("submission-drafts",), interaction="direct")),
    status_code=200,
    dependencies={
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def list_draft_editors(
    draft_id: FromPath[UUID], drafts: Drafts, application: Application, context: SubmissionContext
) -> DraftEditorsResponse:
    """Return the draft's owner and the accounts invited to edit its answers."""
    draft = await drafts.get_accessible(draft_id)
    public_ids = await application.accounts.public_ids(draft.account_ids)
    return DraftEditorsResponse.from_domain(draft, public_ids)


@post(
    "/drafts/{draft_id:uuid}/editors",
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    operation_id="submission_draft_editors_add",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=contract(cli=cli_command("draft.editors.add", features=("submission-drafts",), interaction="direct")),
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def add_draft_editor(
    draft_id: FromPath[UUID],
    data: JSONBody[DraftEditorRequest],
    drafts: Drafts,
    application: Application,
    context: SubmissionContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> DraftEditorsResponse:
    """Let the owner invite an account to edit answers. Only the owner can submit or discard the draft.

    Inviting a current editor or the owner changes nothing. Drafts that edit a published build
    cannot be shared.
    """
    account_id = await application.accounts.resolve_public_id(data.account_id)
    draft = await drafts.add_editor(draft_id, account_id)
    public_ids = await application.accounts.public_ids(draft.account_ids)
    return DraftEditorsResponse.from_domain(draft, public_ids)


@delete(
    "/drafts/{draft_id:uuid}/editors/{account_id:uuid}",
    responses=responses(401, 403, 404, 409, 422, 503),
    operation_id="submission_draft_editors_remove",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=contract(cli=cli_command("draft.editors.remove", features=("submission-drafts",), interaction="direct")),
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "drafts": Provide(get_submission_drafts, sync_to_thread=False),
        "context": Provide(authenticated_submission_context),
    },
)
@private_response
async def remove_draft_editor(
    draft_id: FromPath[UUID],
    account_id: FromPath[UUID],
    drafts: Drafts,
    application: Application,
    context: SubmissionContext,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> DraftEditorsResponse:
    """Remove an editor. The owner can remove anyone; an editor can remove only themselves."""
    target = await application.accounts.resolve_public_id(account_id)
    draft = await drafts.remove_editor(draft_id, target)
    public_ids = await application.accounts.public_ids(draft.account_ids)
    return DraftEditorsResponse.from_domain(draft, public_ids)


async def submission_reader(caller: NamedDependency[SkipValidation[Caller]]) -> ActingContext:
    """Use browser session authority for account portfolio and reviewer reads."""
    if caller.kind != "account":
        raise AuthenticationError
    return caller.context()


@get(
    "/",
    dependencies={"context": Provide(submission_reader)},
    operation_id="submissions_list",
    security=[WEB],
    opt=contract(cli=transport_only()),
    responses=responses(401, 403, 422, 503),
)
@private_response
async def list_submissions(
    application: Application,
    context: SubmissionContext,
    status: FromQuery[list[SubmissionStatus] | None] = None,
    history: FromQuery[bool | None] = None,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
) -> Page[SubmissionSummary]:
    """List the signed-in account's submissions, newest first."""
    filters = SubmissionListFilters(tuple(status or ()))
    if history is not None:
        filters = COMPLETED_SUBMISSIONS if history else ACTIVE_SUBMISSIONS
    page = await application.viewer_queries.submissions(
        resolve_selector(offset=offset, cursor=cursor, sort=sort),
        page_size,
        filters=filters,
    )
    return Page.from_domain(page)


@get(
    "/{submission_id:uuid}",
    dependencies={"context": Provide(submission_reader)},
    operation_id="submissions_get",
    security=[WEB],
    opt=contract(cli=transport_only()),
    responses=responses(401, 403, 404, 422, 503),
)
@private_response
async def get_submission(
    submission_id: FromPath[UUID],
    request: Request,
    application: Application,
    caller: SubmissionCaller,
    context: SubmissionContext,
    review_session_id: FromQuery[int | None] = None,
) -> SubmissionView:
    """Open one submission with the build under review.

    Its submitter and reviewers can always read it. Any other signed-in account can while its
    vote is open, with the edits and decisions but no messages.
    """
    detail = await application.viewer_queries.submission(submission_id, review_session_id=review_session_id)
    return await BrowserViews(application, caller).submission(detail, request)


class SubmissionDecision(BaseModel):
    revision: int
    decision: Decision
    reasons: list[ReasonChoice] = Field(default_factory=list, max_length=10)
    """Why staff reject or ask for changes. Asking for changes needs at least one."""
    message: str | None = Field(default=None, max_length=MESSAGE_LIMIT)
    """Written to the submission's conversation with the decision."""


@post(
    "/{submission_id:uuid}/decision",
    operation_id="submissions_decide",
    security=[WEB_WRITE],
    opt=contract(cli=transport_only()),
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    status_code=200,
    before_request=reserve_edit_before_request,
    dependencies={
        "context": Provide(submission_reader),
        "operation_id": Provide(edit_operation_id, sync_to_thread=False),
    },
)
@private_response
async def decide_submission(
    submission_id: FromPath[UUID],
    data: JSONBody[SubmissionDecision],
    application: Application,
    context: SubmissionContext,
    operation_id: NamedDependency[UUID],
) -> SubmissionDetail:
    """Apply a review decision to the displayed candidate revision."""
    return await application.submission_reviews.decide(
        submission_id, data.revision, data.decision, operation_id, reasons=data.reasons, message=data.message
    )


class ConversationPost(BaseModel):
    kind: Literal[EntryKind.MESSAGE, EntryKind.NOTE]
    """A message everyone in the conversation reads, or a note for staff only."""
    body: str = Field(min_length=1, max_length=MESSAGE_LIMIT)
    field: str | None = Field(default=None, max_length=100)
    """The edit-form field it is about."""
    signed_as_staff: bool = False
    """Show a staff message to its readers as from "Staff" instead of by name."""


@post(
    "/{submission_id:uuid}/conversation",
    operation_id="submissions_converse",
    security=[WEB_WRITE],
    opt=contract(cli=transport_only()),
    responses=responses(400, 401, 403, 404, 422, 503),
    status_code=200,
    before_request=reserve_idempotent_before_request,
    dependencies={"context": Provide(submission_reader)},
)
@private_response
async def converse(
    submission_id: FromPath[UUID],
    data: JSONBody[ConversationPost],
    application: Application,
    context: SubmissionContext,
) -> ConversationTimeline:
    """Write to a submission's conversation as one of its participants or as staff."""
    return await application.conversations.post(
        submission_id, data.kind, data.body, field=data.field, signed_as_staff=data.signed_as_staff
    )


@post(
    "/{submission_id:uuid}/withdrawal",
    operation_id="submissions_withdraw",
    security=[WEB_WRITE],
    opt=contract(cli=transport_only()),
    responses=responses(401, 403, 404, 409, 422, 503),
    status_code=200,
    before_request=reserve_idempotent_before_request,
    dependencies={"context": Provide(submission_reader)},
)
@private_response
async def withdraw_submission(
    submission_id: FromPath[UUID], application: Application, context: SubmissionContext
) -> SubmissionDetail:
    """Withdraw the caller's pending submission, closing its review vote without a decision."""
    return await application.submission_reviews.withdraw(submission_id)


@get(
    "/drafts/{draft_id:uuid}/record-preview",
    operation_id="submission_draft_record_preview",
    security=[WEB, DEVICE, MINECRAFT],
    opt=contract(cli=transport_only()),
    responses=responses(401, 403, 404, 422, 503),
    dependencies={"context": Provide(authenticated_submission_context)},
)
@private_response
async def draft_record_preview(
    draft_id: FromPath[UUID], application: Application, context: SubmissionContext
) -> RecordPreview:
    """Preview records for the saved draft revision."""
    return await application.record_previews.draft(draft_id)


@get(
    "/{submission_id:uuid}/record-preview",
    operation_id="submission_record_preview",
    security=[WEB],
    opt=contract(cli=transport_only()),
    responses=responses(401, 403, 404, 422, 503),
    dependencies={"context": Provide(submission_reader)},
)
@private_response
async def submission_record_preview(
    submission_id: FromPath[UUID],
    application: Application,
    context: SubmissionContext,
    review_session_id: FromQuery[int | None] = None,
) -> RecordPreview:
    """Compare the reviewed revision with the current approved population."""
    return await application.record_previews.submission(submission_id, review_session_id)


router = Router(
    path="/submissions",
    tags=["submissions"],
    route_handlers=[
        draft_record_preview,
        submission_record_preview,
        decide_submission,
        converse,
        withdraw_submission,
        list_submissions,
        get_submission,
        list_correction_inbox,
        list_drafts,
        current_form,
        pinned_form,
        form_options,
        create_draft,
        open_edit_draft,
        draft_build_preview,
        get_draft,
        change_draft,
        rebase_draft,
        change_draft_category,
        duplicate_draft,
        submit_draft,
        get_draft_submission,
        list_draft_attempts,
        get_draft_attempt,
        delete_draft,
        list_draft_editors,
        add_draft_editor,
        remove_draft_editor,
    ],
)
