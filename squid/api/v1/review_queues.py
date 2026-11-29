"""Discover accessible review queues and report catalogue inaccuracies."""

from typing import Annotated, Literal

from litestar import Router, get, post
from litestar.params import FromPath, JSONBody, QueryParameter
from pydantic import BaseModel, Field

from squid.api.contract import DEVICE, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import CurrentCaller, Services
from squid.api.idempotency import reserve_idempotent_before_request
from squid.api.private_responses import PRIVATE_RESPONSE
from squid.api.security import requires
from squid.core.errors import NotFoundError
from squid.core.permissions.domain.catalogue import REPORT_LIST, REPORT_RESOLVE, REPORT_SUBMIT
from squid.core.review_queues import REVIEW_QUEUES, ReviewItem, pending_items


class QueueLinks(BaseModel):
    key: str
    pending_path: str | None
    submit_path: str | None


class ReportInput(BaseModel):
    target: Literal["build", "record"]
    target_id: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=2000)


class PendingReport(BaseModel):
    id: int
    target: str
    target_id: int
    reason: str


@get("/", operation_id="review_queue_list", security=[WEB, DEVICE], opt=contract(cli=transport_only()))
async def list_queues(caller: CurrentCaller, services: Services) -> list[QueueLinks]:
    """List queue operations available to this account and credential."""
    caller.require_account_id()
    result = []
    for queue in REVIEW_QUEUES:
        pending = queue.pending_path if await caller.allows(services.permissions, queue.read) else None
        submit = queue.submit_path if queue.submit and await caller.allows(services.permissions, queue.submit) else None
        if pending or submit:
            result.append(QueueLinks(key=queue.key, pending_path=pending, submit_path=submit))
    return result


@post(
    "/reports",
    operation_id="catalogue_report_submit",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(REPORT_SUBMIT)],
    opt=contract(cli=transport_only(), scopes=(REPORT_SUBMIT.name,)),
    before_request=reserve_idempotent_before_request,
)
async def submit_report(caller: CurrentCaller, services: Services, data: JSONBody[ReportInput]) -> int:
    """Report a public build or record and return its report ID."""
    caller.require_account_id()
    return await services.catalogue_reports.submit(data.target, data.target_id, data.reason, context=caller.context())


@get(
    "/reports",
    operation_id="catalogue_report_list",
    security=[WEB, DEVICE],
    guards=[requires(REPORT_LIST)],
    opt=contract(cli=transport_only(), scopes=(REPORT_LIST.name,)),
)
async def pending_reports(
    caller: CurrentCaller,
    services: Services,
    after: Annotated[int, QueryParameter(ge=0)] = 0,
    limit: Annotated[int, QueryParameter(ge=1, le=100)] = 20,
) -> list[PendingReport]:
    """Read unresolved reports oldest first. Pass the last ID as after to continue."""
    caller.require_account_id()
    rows = await services.catalogue_reports.pending(after, limit, context=caller.context())
    return [PendingReport.model_validate(row, from_attributes=True) for row in rows]


@post(
    "/reports/{report_id:int}/resolve",
    operation_id="catalogue_report_resolve",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(REPORT_RESOLVE)],
    opt=contract(cli=transport_only(), scopes=(REPORT_RESOLVE.name,)),
    before_request=reserve_idempotent_before_request,
    status_code=204,
)
async def resolve_report(caller: CurrentCaller, services: Services, report_id: FromPath[int]) -> None:
    """Close a pending report after review."""
    caller.require_account_id()
    await services.catalogue_reports.resolve(report_id, context=caller.context())


@get(
    "/{queue_key:str}/items",
    operation_id="review_queue_items",
    security=[WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def list_items(
    queue_key: FromPath[str],
    caller: CurrentCaller,
    services: Services,
    offset: Annotated[int, QueryParameter(ge=0)] = 0,
    limit: Annotated[int, QueryParameter(ge=1, le=100)] = 20,
) -> list[ReviewItem]:
    """Page the queue's pending decisions oldest first."""
    caller.require_account_id()
    for queue in REVIEW_QUEUES:
        if queue.key == queue_key:
            await caller.require(services.permissions, queue.read)
            return await pending_items(queue, services, offset, limit, context=caller.context())
    raise NotFoundError


router = Router(
    path="/review-queues",
    tags=["catalogue"],
    opt={PRIVATE_RESPONSE: True},
    route_handlers=[list_items, list_queues, submit_report, pending_reports, resolve_report],
)
