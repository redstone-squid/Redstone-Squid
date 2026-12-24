"""Track files a draft still needs before it can be finalized.

Each supplied-file requirement has a source ID that remains visible while the
file is missing, registered, or explicitly discarded. A replacement stays outside the draft until its bytes are registered and a
revision-checked edit swaps both memberships.
"""

import tempfile
from http import HTTPStatus
from pathlib import Path
from typing import Annotated
from uuid import UUID

import anyio
from litestar import Request, Response, Router, delete, get, put
from litestar.di import NamedDependency, Provide
from litestar.dto import DataclassDTO, DTOConfig
from litestar.exceptions import HTTPException
from litestar.params import FromPath, FromQuery, QueryParameter, SkipValidation

from squid.api.attachment_edits import AttachmentEdit, attachment_edit_request
from squid.api.contract import DEVICE, MINECRAFT, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import Application
from squid.api.idempotency import edit_operation_id, reserve_edit_request
from squid.api.request_body import streams_own_body
from squid.api.v1.submissions import SubmissionContext, authenticated_submission_context, get_submission_edits
from squid.core.errors import ValidationError
from squid.core.submissions.application.attachment_edits import AttachmentValues, FileMembership
from squid.core.submissions.application.intake import SubmissionAttachmentIntake, SuppliedAttachment


class SuppliedFileDTO(DataclassDTO[SuppliedAttachment]):
    """Expose retained requirements without source locations or history-management details."""

    __schema_name__ = "SuppliedFileResponse"
    config = DTOConfig(include={"id", "filename", "kind", "status"})


def intake_service(application: Application) -> SubmissionAttachmentIntake:
    return application.submission_intake


Intake = NamedDependency[SkipValidation[SubmissionAttachmentIntake]]
_READ = contract(cli=transport_only())
_WRITE = contract(cli=transport_only())


@get(
    "/",
    operation_id="submission_supplied_file_list",
    security=[WEB, DEVICE, MINECRAFT],
    opt=_READ,
    status_code=200,
    dependencies={
        "context": Provide(authenticated_submission_context),
        "intake": Provide(intake_service, sync_to_thread=False),
    },
)
async def list_files(draft_id: FromPath[UUID], context: SubmissionContext, intake: Intake) -> list[SuppliedAttachment]:
    """List unresolved, registered, and explicitly discarded supplied files."""
    return list(await intake.list(draft_id))


@put(
    "/{source_id:uuid}",
    operation_id="submission_supplied_file_upload",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    status_code=202,
    opt={
        **_WRITE,
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        },
    },
    dependencies={"context": Provide(authenticated_submission_context)},
)
@streams_own_body
async def upload_file(
    draft_id: FromPath[UUID],
    source_id: FromPath[UUID],
    request: Request,
    context: SubmissionContext,
    application: Application,
    filename: Annotated[str, QueryParameter(min_length=1, max_length=255)],
    replaces: FromQuery[UUID | None] = None,
) -> list[SuppliedAttachment]:
    """Upload a source or atomically replace an existing supplied file."""
    intake = application.submission_intake
    content_type = request.headers.get("content-type")
    command = None
    if replaces is None:
        await intake.reserve(draft_id, source_id, filename, content_type)
    else:
        command = await application.submission_uploads.stage_replacement(
            draft_id, replaces, source_id, filename, content_type
        )
    try:
        with tempfile.TemporaryDirectory(prefix="squid-api-intake-") as directory:
            path = Path(directory) / "source"
            await _receive(request, path, max_bytes=intake.max_file_bytes(filename, content_type))
            await intake.register_file(draft_id, source_id, path, content_type)
    except Exception:
        await intake.fail(draft_id, source_id)
        raise
    if command is not None:
        await application.edits.execute(command)
    return await list_files.fn(draft_id, context, intake)


async def _receive(request: Request, path: Path, *, max_bytes: int) -> None:
    """Stream a supplied file to disk within the size limit and a 60-second timeout."""
    size = 0
    try:
        with anyio.fail_after(60), path.open("wb") as output:
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_bytes:
                    message = f"This file exceeds the upload limit of {max_bytes} bytes."
                    raise ValidationError(message)
                output.write(chunk)
    except TimeoutError as error:
        msg = "The upload took too long."
        raise HTTPException(msg, status_code=HTTPStatus.REQUEST_TIMEOUT) from error


@delete(
    "/{source_id:uuid}",
    operation_id="submission_supplied_file_discard",
    security=[WEB_WRITE, DEVICE, MINECRAFT],
    opt=_WRITE,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_edit_request),
        "context": Provide(authenticated_submission_context),
        "intake": Provide(intake_service, sync_to_thread=False),
        "edit": Provide(attachment_edit_request, sync_to_thread=False),
        "runner": Provide(get_submission_edits, sync_to_thread=False),
        "operation_id": Provide(edit_operation_id, sync_to_thread=False),
    },
)
async def discard_file(
    draft_id: FromPath[UUID],
    source_id: FromPath[UUID],
    context: SubmissionContext,
    intake: Intake,
    edit: AttachmentEdit,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[list[SuppliedAttachment]]:
    """Explicitly resolve a file that does not belong to this candidate."""
    response_headers: dict[str, str] = {}
    response_headers["ETag"] = await edit.save(
        AttachmentValues(files=(FileMembership(source_id=source_id, present=False),))
    )
    return Response(content=await list_files.fn(draft_id, context, intake), headers=response_headers, status_code=200)


router = Router(
    return_dto=SuppliedFileDTO,
    path="/submissions/drafts/{draft_id:uuid}/supplied-files",
    tags=["submissions"],
    route_handlers=[list_files, upload_file, discard_file],
)
