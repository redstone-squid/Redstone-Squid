"""Private schematic intake and explicit per-draft file selection."""

from typing import Annotated, Self, override
from uuid import UUID

from litestar import Request, Response, Router, delete, get, post, put
from litestar.di import NamedDependency, Provide
from litestar.params import FromPath, JSONBody, QueryParameter, SkipValidation
from pydantic import BaseModel, Field

from squid.api.attachment_edits import AttachmentEdit, attachment_edit_request
from squid.api.contract import DEVICE, MINECRAFT, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import Application, get_schematics
from squid.api.idempotency import edit_operation_id, reserve_edit_request, reserve_idempotent_request
from squid.api.request_body import streams_own_body
from squid.api.v1.schemas import FromDomain
from squid.api.v1.submissions import SubmissionContext, authenticated_submission_context, get_submission_edits
from squid.core.errors import ValidationError
from squid.core.schematics.domain.flight import MAX_LAUNCHES, Launch
from squid.core.submissions.application.attachment_edits import AttachmentValues, FileMembership
from squid.core.submissions.application.schematic_inference import SchematicSubmissionSuggestions
from squid.core.submissions.application.schematics import DraftSchematicService, SchematicLookalike
from squid.core.submissions.domain.schematics import DraftSchematic, DraftSchematicState


class DraftSchematicResponse(FromDomain[DraftSchematic]):
    """Expose source metadata without private storage paths."""

    id: UUID
    filename: str
    sha256: str | None
    byte_size: int | None
    state: DraftSchematicState
    primary: bool
    discarded: bool
    launches: tuple[Launch, ...]

    @classmethod
    @override
    def from_domain(cls, schematic: DraftSchematic, /) -> Self:
        return cls(
            id=schematic.id,
            filename=schematic.filename,
            sha256=schematic.sha256,
            byte_size=schematic.byte_size,
            state=schematic.state,
            primary=schematic.primary,
            discarded=schematic.discarded,
            launches=schematic.launches,
        )


class AttachSchematicRequest(BaseModel):
    """Reference a file already supplied to another draft owned by the same account."""

    source_draft_id: UUID


class SchematicLaunchesRequest(BaseModel):
    """Every way to start a flying machine, replacing those given before."""

    launches: list[Launch] = Field(max_length=MAX_LAUNCHES)


def schematic_service(application: Application) -> DraftSchematicService:
    return application.submission_schematics


Schematics = NamedDependency[SkipValidation[DraftSchematicService]]
_READ = contract(cli=transport_only())
_WRITE = contract(cli=transport_only())


def _check_size(size: int, maximum: int) -> None:
    if size > maximum:
        message = "Schematic exceeds the upload limit."
        raise ValidationError(message)


@get(
    "/",
    operation_id="submission_schematic_list",
    security=[WEB, DEVICE, MINECRAFT],
    opt=_READ,
    status_code=200,
    dependencies={
        "context": Provide(authenticated_submission_context),
        "schematics": Provide(schematic_service, sync_to_thread=False),
    },
)
async def list_schematics(
    draft_id: FromPath[UUID], context: SubmissionContext, schematics: Schematics
) -> list[DraftSchematicResponse]:
    """List retained sources, including failures and explicit discards."""
    return [DraftSchematicResponse.from_domain(source) for source in await schematics.list(draft_id)]


@get(
    "/{upload_id:uuid}/suggestions",
    operation_id="submission_schematic_suggestions",
    security=[WEB, DEVICE, MINECRAFT],
    opt=_READ,
    dependencies={
        "context": Provide(authenticated_submission_context),
        "schematics": Provide(schematic_service, sync_to_thread=False),
    },
)
async def schematic_suggestions(
    draft_id: FromPath[UUID], upload_id: FromPath[UUID], context: SubmissionContext, schematics: Schematics
) -> SchematicSubmissionSuggestions:
    """Suggest reviewable answers from a retained upload; pending uploads have no suggestions."""
    return await schematics.suggestions(draft_id, upload_id)


@get(
    "/{upload_id:uuid}/lookalikes",
    operation_id="submission_schematic_lookalikes",
    security=[WEB, DEVICE, MINECRAFT],
    opt=_READ,
    dependencies={
        "context": Provide(authenticated_submission_context),
        "schematics": Provide(schematic_service, sync_to_thread=False),
    },
)
async def schematic_lookalikes(
    draft_id: FromPath[UUID], upload_id: FromPath[UUID], context: SubmissionContext, schematics: Schematics
) -> list[SchematicLookalike]:
    """List public builds a new build's upload resembles, closest first. Comparing can take 15 seconds."""
    return list(await schematics.lookalikes(draft_id, upload_id))


@put(
    "/{upload_id:uuid}",
    operation_id="submission_schematic_upload",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    status_code=202,
    opt={
        **_WRITE,
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        },
    },
    dependencies={
        "context": Provide(authenticated_submission_context),
        "schematics": Provide(schematic_service, sync_to_thread=False),
    },
)
@streams_own_body
async def upload_schematic(
    draft_id: FromPath[UUID],
    upload_id: FromPath[UUID],
    request: Request,
    context: SubmissionContext,
    schematics: Schematics,
    filename: Annotated[str, QueryParameter(min_length=1, max_length=255)],
) -> DraftSchematicResponse:
    """Upload or retry one stable source ID while keeping its bytes private."""
    await schematics.reserve(draft_id, filename=filename, upload_id=upload_id)
    data = bytearray()
    try:
        async for chunk in request.stream():
            _check_size(len(data) + len(chunk), schematics.max_bytes)
            data.extend(chunk)
        source = await schematics.upload(draft_id, filename=filename, data=bytes(data), upload_id=upload_id)
    except Exception:
        await schematics.fail(draft_id, upload_id)
        raise
    return DraftSchematicResponse.from_domain(source)


@post(
    "/{upload_id:uuid}/primary",
    operation_id="submission_schematic_primary",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=_WRITE,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_edit_request),
        "context": Provide(authenticated_submission_context),
        "schematics": Provide(schematic_service, sync_to_thread=False),
        "edit": Provide(attachment_edit_request, sync_to_thread=False),
        "runner": Provide(get_submission_edits, sync_to_thread=False),
        "operation_id": Provide(edit_operation_id, sync_to_thread=False),
    },
)
async def select_primary(
    draft_id: FromPath[UUID],
    upload_id: FromPath[UUID],
    context: SubmissionContext,
    schematics: Schematics,
    edit: AttachmentEdit,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[list[DraftSchematicResponse]]:
    """Explicitly select the primary schematic for this draft."""
    response_headers: dict[str, str] = {}
    response_headers["ETag"] = await edit.save(AttachmentValues(primary=upload_id, select_primary=True))
    return Response(
        content=await list_schematics.fn(draft_id, context, schematics), headers=response_headers, status_code=200
    )


@delete(
    "/{upload_id:uuid}",
    operation_id="submission_schematic_discard",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=_WRITE,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_edit_request),
        "context": Provide(authenticated_submission_context),
        "schematics": Provide(schematic_service, sync_to_thread=False),
        "edit": Provide(attachment_edit_request, sync_to_thread=False),
        "runner": Provide(get_submission_edits, sync_to_thread=False),
        "operation_id": Provide(edit_operation_id, sync_to_thread=False),
    },
)
async def discard_schematic(
    draft_id: FromPath[UUID],
    upload_id: FromPath[UUID],
    context: SubmissionContext,
    schematics: Schematics,
    edit: AttachmentEdit,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[list[DraftSchematicResponse]]:
    """Discard one draft reference; other candidates keep their source."""
    response_headers: dict[str, str] = {}
    response_headers["ETag"] = await edit.save(
        AttachmentValues(files=(FileMembership(source_id=upload_id, present=False),))
    )
    return Response(
        content=await list_schematics.fn(draft_id, context, schematics), headers=response_headers, status_code=200
    )


@post(
    "/{upload_id:uuid}/attach",
    operation_id="submission_schematic_attach",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=_WRITE,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "context": Provide(authenticated_submission_context),
        "schematics": Provide(schematic_service, sync_to_thread=False),
    },
)
async def attach_schematic(
    draft_id: FromPath[UUID],
    upload_id: FromPath[UUID],
    data: JSONBody[AttachSchematicRequest],
    context: SubmissionContext,
    schematics: Schematics,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> list[DraftSchematicResponse]:
    """Assign an already supplied file to another candidate without another upload."""
    await schematics.attach(data.source_draft_id, draft_id, upload_id)
    return await list_schematics.fn(draft_id, context, schematics)


@put(
    "/{upload_id:uuid}/launches",
    operation_id="submission_schematic_launches",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=_WRITE,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "context": Provide(authenticated_submission_context),
        "schematics": Provide(schematic_service, sync_to_thread=False),
    },
)
async def set_schematic_launches(
    draft_id: FromPath[UUID],
    upload_id: FromPath[UUID],
    data: JSONBody[SchematicLaunchesRequest],
    context: SubmissionContext,
    schematics: Schematics,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> list[DraftSchematicResponse]:
    """Say how to start a flying machine. Its file is then measured again, started that way."""
    await schematics.set_launches(draft_id, upload_id, tuple(data.launches))
    return await list_schematics.fn(draft_id, context, schematics)


router = Router(
    dependencies={"schematics": Provide(get_schematics, sync_to_thread=False)},
    path="/submissions/drafts/{draft_id:uuid}/schematics",
    tags=["submissions"],
    route_handlers=[
        schematic_lookalikes,
        schematic_suggestions,
        list_schematics,
        upload_schematic,
        select_primary,
        discard_schematic,
        attach_schematic,
        set_schematic_launches,
    ],
)
