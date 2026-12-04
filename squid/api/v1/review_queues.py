"""Discover accessible review queues and report published builds."""

from typing import Annotated, Literal, Self

from litestar import Router, get, post
from litestar.params import FromPath, JSONBody, QueryParameter
from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from squid.api.contract import DEVICE, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import CurrentCaller, Services
from squid.api.idempotency import reserve_idempotent_before_request
from squid.api.private_responses import PRIVATE_RESPONSE
from squid.api.security import requires
from squid.core.accounts.domain import IdentityProvider
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildCategory
from squid.core.errors import NotFoundError
from squid.core.permissions.domain.catalogue import REPORT_LIST, REPORT_RESOLVE, REPORT_SUBMIT
from squid.core.reports.application import ReportCase
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport
from squid.core.review_queues import REVIEW_QUEUES, ReviewItem


class QueueLinks(BaseModel):
    key: str
    pending_path: str | None
    submit_path: str | None


class ReportInput(BaseModel):
    build_id: int = Field(gt=0)
    kind: ReportKind
    note: str | None = Field(default=None, max_length=2000)
    category: BuildCategory | None = None
    """Required for wrong_category: where the build belongs instead."""


class Report(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: ReportKind
    category: BuildCategory | None
    note: str | None
    created_at: Instant


class GroupedReport(Report):
    reporter: str | None
    """The reporter's Discord name, or null when the account is gone or has none."""


class ReportGroupView(BaseModel):
    """Every open report of one kind on one build. Resolving closes them together."""

    build: PublicBuildSummary
    kind: ReportKind
    reports: list[GroupedReport]

    @classmethod
    def from_case(cls, case: ReportCase) -> Self:
        def reporter(report: CatalogueReport) -> str | None:
            account = case.reporter(report)
            identity = None if account is None else account.most_recent_identity_for(IdentityProvider.DISCORD)
            return None if identity is None else identity.display_name

        return cls(
            build=PublicBuildSummary.from_build(case.build),
            kind=case.group.kind,
            reports=[
                GroupedReport(**Report.model_validate(r).model_dump(), reporter=reporter(r)) for r in case.group.reports
            ],
        )


class TakeDown(BaseModel):
    feedback: str | None = Field(default=None, max_length=2000)
    """Why the build was taken down, shown to its maintainers."""


class Resolution(BaseModel):
    outcome: Literal[ReportStatus.ACTIONED, ReportStatus.DISMISSED]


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
    """Report a published build and return the report ID.

    Reporting the same build for the same reason again updates your open report.
    """
    caller.require_account_id()
    return await services.catalogue_reports.submit(
        data.build_id, data.kind, note=data.note, category=data.category, context=caller.context()
    )


@get(
    "/reports",
    operation_id="catalogue_report_list",
    security=[WEB, DEVICE],
    guards=[requires(REPORT_LIST)],
    opt=contract(cli=transport_only(), scopes=(REPORT_LIST.name,)),
)
async def open_reports(
    caller: CurrentCaller,
    services: Services,
    offset: Annotated[int, QueryParameter(ge=0)] = 0,
    limit: Annotated[int, QueryParameter(ge=1, le=100)] = 20,
) -> list[ReportGroupView]:
    """Page open reports grouped by build and kind, oldest first."""
    caller.require_account_id()
    cases = await services.catalogue_reports.open_cases(offset, limit, context=caller.context())
    return [ReportGroupView.from_case(case) for case in cases]


@get(
    "/reports/builds/{build_id:int}",
    operation_id="catalogue_report_list_build",
    security=[WEB, DEVICE],
    opt=contract(cli=transport_only()),
)
async def build_reports(caller: CurrentCaller, services: Services, build_id: FromPath[int]) -> list[Report]:
    """Read the open reports on a build you maintain or moderate."""
    caller.require_account_id()
    return [
        Report.model_validate(r)
        for r in await services.catalogue_reports.open_for_build(build_id, context=caller.context())
    ]


@post(
    "/reports/builds/{build_id:int}/{kind:str}/resolve",
    operation_id="catalogue_report_resolve",
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    before_request=reserve_idempotent_before_request,
    status_code=204,
)
async def resolve_reports(
    caller: CurrentCaller,
    services: Services,
    build_id: FromPath[int],
    kind: FromPath[ReportKind],
    data: JSONBody[Resolution],
) -> None:
    """Close every open report of this kind on the build.

    Maintainers may settle incorrect-data reports on their own builds.
    """
    caller.require_account_id()
    await services.catalogue_reports.resolve(build_id, kind, data.outcome, context=caller.context())


@post(
    "/reports/builds/{build_id:int}/take-down",
    operation_id="catalogue_report_take_down",
    security=[WEB_WRITE, DEVICE],
    guards=[requires(REPORT_RESOLVE)],
    opt=contract(cli=transport_only(), scopes=(REPORT_RESOLVE.name,)),
    before_request=reserve_idempotent_before_request,
    status_code=204,
)
async def take_down(
    caller: CurrentCaller, services: Services, build_id: FromPath[int], data: JSONBody[TakeDown]
) -> None:
    """Reject a published build and close every open report on it."""
    caller.require_account_id()
    await services.catalogue_reports.take_down(build_id, data.feedback, context=caller.context())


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
            return await queue.items(services, offset, limit, context=caller.context())
    raise NotFoundError


router = Router(
    path="/review-queues",
    tags=["catalogue"],
    opt={PRIVATE_RESPONSE: True},
    route_handlers=[list_items, list_queues, submit_report, open_reports, build_reports, resolve_reports, take_down],
)
