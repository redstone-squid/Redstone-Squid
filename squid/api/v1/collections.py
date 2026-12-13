"""Catalogue collection management and shared reads."""

from typing import Annotated
from uuid import UUID

from litestar import Response, Router, delete, get, post, put
from litestar.di import NamedDependency, Provide
from litestar.params import FromPath, FromQuery, JSONBody, QueryParameter, SkipValidation
from pydantic import BaseModel, Field

from squid.api.contract import ANONYMOUS, DEVICE, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import Application, CurrentCaller
from squid.api.errors import responses
from squid.api.idempotency import reserve_idempotent_request
from squid.api.pagination import CursorParam, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.revisions import EDIT_ETAG, IfMatch, expected_revision, revision_etag
from squid.api.security import requires
from squid.core.collections.service import (
    CatalogueTarget,
    CollectionCreate,
    CollectionDetail,
    CollectionMemberships,
    CollectionSettings,
    CollectionSummary,
    CreatorTarget,
    EditNote,
    InsertEntry,
    MoveEntry,
    RemoveEntry,
)
from squid.core.edits.domain import EditTarget, Revision
from squid.core.errors import ValidationError
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.domain.catalogue import ACCOUNT_SELF_MANAGE, ACCOUNT_SELF_READ


class CollectionEntryNote(BaseModel):
    note: Annotated[str | None, Field(max_length=4000)]


class CollectionEntryPosition(BaseModel):
    before_entry_id: UUID | None


def collection_response[T: CollectionSummary](result: T, status_code: int = 200) -> Response[T]:
    version = Revision(EditTarget("collection", str(result.id)), result.revision)
    return Response(result, status_code=status_code, headers={"ETag": revision_etag(version)})


def precondition(collection_id: UUID, if_match: str | None) -> int | None:
    return expected_revision(EditTarget("collection", str(collection_id)), if_match).value


@get(
    "/",
    operation_id="collections_list",
    responses=responses(400, 401, 403, 422, 503),
    security=[WEB, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_READ)],
)
async def list_collections(
    application: Application,
    caller: CurrentCaller,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    build_id: Annotated[int | None, QueryParameter(ge=1, le=2**63 - 1)] = None,
    record_id: Annotated[int | None, QueryParameter(ge=1, le=2**63 - 1)] = None,
    creator_id: FromQuery[UUID | None] = None,
    tag_id: Annotated[int | None, QueryParameter(ge=1, le=2**63 - 1)] = None,
) -> Page[CollectionSummary]:
    """List collections by last edit, optionally showing membership of one target."""
    if sum(value is not None for value in (build_id, record_id, creator_id, tag_id)) > 1:
        msg = "Select at most one collection target."
        raise ValidationError(msg)
    target = None
    if build_id is not None:
        target = CatalogueTarget(kind="build", id=build_id)
    elif record_id is not None:
        target = CatalogueTarget(kind="record", id=record_id)
    elif creator_id is not None:
        target = CreatorTarget(kind="creator", id=creator_id)
    elif tag_id is not None:
        target = CatalogueTarget(kind="tag", id=tag_id)
    selector = resolve_selector(offset=offset, cursor=cursor, sort=sort)
    return Page.from_domain(await application.collections.list_owned(selector, page_size, target))


@get(
    "/{collection_id:uuid}",
    operation_id="collections_get",
    responses=responses(404, 422, 503),
    security=[ANONYMOUS, WEB, DEVICE],
    response_headers=[EDIT_ETAG],
    opt=contract(cli=transport_only()),
)
async def get_collection(
    collection_id: FromPath[UUID], application: Application, caller: CurrentCaller
) -> Response[CollectionDetail]:
    """Read a shared collection or one owned by the caller."""
    include_private = caller.account_id is not None and await caller.allows(application.permissions, ACCOUNT_SELF_READ)
    return collection_response(await application.collections.get(collection_id, include_private=include_private))


@post(
    "/",
    operation_id="collections_create",
    status_code=201,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    response_headers=[EDIT_ETAG],
)
async def create_collection(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    data: JSONBody[CollectionCreate],
) -> Response[CollectionSummary]:
    """Create a collection owned by the caller."""
    return collection_response(await application.collections.create(data), 201)


@post(
    "/memberships",
    operation_id="collections_memberships",
    status_code=204,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def save_memberships(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    data: JSONBody[CollectionMemberships],
) -> None:
    """Apply collection changes and optional creation atomically."""
    await application.collections.memberships(data)


@put(
    "/{collection_id:uuid}",
    operation_id="collections_update",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    response_headers=[EDIT_ETAG],
)
async def update_collection(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    data: JSONBody[CollectionSettings],
    collection_id: FromPath[UUID],
    if_match: IfMatch = None,
) -> Response[CollectionDetail]:
    """Replace the collection title and visibility."""
    return collection_response(
        await application.collections.edit(collection_id, precondition(collection_id, if_match), data)
    )


@post(
    "/{collection_id:uuid}/entries",
    operation_id="collections_entries_add",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    response_headers=[EDIT_ETAG],
)
async def add_entry(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    data: JSONBody[InsertEntry],
    collection_id: FromPath[UUID],
    if_match: IfMatch = None,
) -> Response[CollectionDetail]:
    """Insert an item before another entry or append it."""
    return collection_response(
        await application.collections.edit(collection_id, precondition(collection_id, if_match), data)
    )


@put(
    "/{collection_id:uuid}/entries/{entry_id:uuid}/note",
    operation_id="collections_entries_note",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    response_headers=[EDIT_ETAG],
)
async def update_note(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    data: JSONBody[CollectionEntryNote],
    collection_id: FromPath[UUID],
    entry_id: FromPath[UUID],
    if_match: IfMatch = None,
) -> Response[CollectionDetail]:
    """Replace or clear the note on an entry."""
    return collection_response(
        await application.collections.edit(
            collection_id, precondition(collection_id, if_match), EditNote(entry_id, data.note)
        )
    )


@put(
    "/{collection_id:uuid}/entries/{entry_id:uuid}/position",
    operation_id="collections_entries_move",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    response_headers=[EDIT_ETAG],
)
async def move_entry(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    data: JSONBody[CollectionEntryPosition],
    collection_id: FromPath[UUID],
    entry_id: FromPath[UUID],
    if_match: IfMatch = None,
) -> Response[CollectionDetail]:
    """Move an entry before another entry or to the end."""
    return collection_response(
        await application.collections.edit(
            collection_id, precondition(collection_id, if_match), MoveEntry(entry_id, data.before_entry_id)
        )
    )


@delete(
    "/{collection_id:uuid}/entries/{entry_id:uuid}",
    operation_id="collections_entries_remove",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    response_headers=[EDIT_ETAG],
)
async def remove_entry(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    collection_id: FromPath[UUID],
    entry_id: FromPath[UUID],
    if_match: IfMatch = None,
) -> Response[CollectionDetail]:
    """Remove one entry."""
    return collection_response(
        await application.collections.edit(collection_id, precondition(collection_id, if_match), RemoveEntry(entry_id))
    )


@delete(
    "/{collection_id:uuid}",
    operation_id="collections_delete",
    status_code=204,
    responses=responses(400, 401, 403, 404, 409, 412, 422, 503),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def delete_collection(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    collection_id: FromPath[UUID],
    if_match: IfMatch = None,
) -> None:
    """Delete the collection and its entries."""
    await application.collections.delete(collection_id, precondition(collection_id, if_match))


router = Router(
    path="/collections",
    tags=["collections"],
    opt={"x-squid-private-response": True},
    route_handlers=[
        list_collections,
        get_collection,
        create_collection,
        save_memberships,
        update_collection,
        add_entry,
        update_note,
        move_entry,
        remove_entry,
        delete_collection,
    ],
)
