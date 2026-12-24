"""HTTP access to recalculation proposals: inferred changes to an existing build, held for review.

The routes live under `/submissions/revisions` and their operation IDs say `submission_revision_*`
because clients already call them by those names. They serve the same recalculation proposals.
"""

from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from litestar import Router, get, post
from litestar.di import NamedDependency, Provide
from litestar.params import FromPath, FromQuery, JSONBody, SkipValidation
from msgspec import Meta
from pydantic import BaseModel, Field
from whenever import Instant

from squid.api.contract import DEVICE, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import Application, CurrentCaller
from squid.api.idempotency import reserve_idempotent_request
from squid.api.pagination import (
    CursorParam,
    OffsetParam,
    Page,
    PageSizeParam,
    resolve_selector,
)
from squid.api.private_responses import private_response
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildSpec
from squid.core.errors import JSONValue
from squid.core.pagination import ChronologicalSort
from squid.core.pagination import Page as PageResult
from squid.core.snowflake import Snowflake
from squid.core.submissions.application.recalculation import RecalculationProposalService
from squid.core.submissions.application.recalculation_values import (
    RecalculationProposal,
    RecalculationProposalFilters,
    RecalculationProposalSort,
    RecalculationProposalStatus,
)


class RecalculationProposalResponse(BaseModel):
    """A private candidate, its retained diff, and any committed approval receipt."""

    id: UUID
    run_id: UUID
    source_message_id: Snowflake
    source_content: str | None
    source_link: str | None
    linked_builds: list[PublicBuildSummary]
    build: PublicBuildSummary | None
    spec: BuildSpec
    build_id: int | None
    expected_revision: int | None
    before: dict[str, JSONValue]
    after: dict[str, JSONValue]
    status: RecalculationProposalStatus
    created_at: str
    applied_at: str | None
    expires_at: str
    applied_revision: int | None

    @classmethod
    async def for_proposals(
        cls, application: Application, proposals: Sequence[RecalculationProposal]
    ) -> list[RecalculationProposalResponse]:
        if not proposals:
            return []
        sources = await application.submission_recalculations.sources(proposals)
        ids = {i for source in sources.values() for i in source.build_ids}
        ids.update(p.build_id for p in proposals if p.build_id is not None)
        builds = {b.id: b for b in await application.build_queries.get_summaries(sorted(ids))}
        result = []
        for proposal in proposals:
            source = sources.get(proposal.source_message_id)
            result.append(
                cls(
                    source_content=source.content if source else None,
                    source_link=source.link if source else None,
                    linked_builds=[builds[i] for i in source.build_ids if i in builds] if source else [],
                    build=builds.get(proposal.build_id) if proposal.build_id is not None else None,
                    id=proposal.id,
                    run_id=proposal.run_id,
                    source_message_id=proposal.source_message_id,
                    spec=proposal.spec,
                    build_id=proposal.build_id,
                    expected_revision=proposal.expected_revision,
                    before=proposal.before,
                    after=proposal.after,
                    status=proposal.status_at(Instant.now()),
                    created_at=proposal.created_at.format_iso(),
                    applied_at=proposal.applied_at.format_iso() if proposal.applied_at else None,
                    expires_at=proposal.expires_at.format_iso(),
                    applied_revision=proposal.applied_revision,
                )
            )
        return result


class RecalculationMatchRequest(BaseModel):
    """Choose a source-linked build; renewing review retains the old proposal."""

    build_id: int = Field(gt=0)
    renew: bool = False


def recalculation_proposals(application: Application) -> RecalculationProposalService:
    return application.submission_recalculations


Proposals = NamedDependency[SkipValidation[RecalculationProposalService]]
_READ = contract(cli=transport_only())
_WRITE = contract(cli=transport_only())


@get(
    "/",
    operation_id="submission_revision_list",
    security=[WEB, DEVICE],
    opt=_READ,
    status_code=200,
    dependencies={"proposals": Provide(recalculation_proposals, sync_to_thread=False)},
)
@private_response
async def list_proposals(
    caller: CurrentCaller,
    proposals: Proposals,
    application: Application,
    status: FromQuery[list[RecalculationProposalStatus] | None] = None,
    build_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    sort: FromQuery[RecalculationProposalSort] = RecalculationProposalSort.ID,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
) -> Page[RecalculationProposalResponse]:
    """Page recalculation proposals for staff review; `status=pending&sort=oldest` is the review queue."""
    caller.require_account_id()
    page = await proposals.list_page(
        RecalculationProposalFilters(tuple(status or ()), tuple(build_id or ())),
        sort=sort,
        selector=resolve_selector(offset=offset, cursor=cursor),
        page_size=page_size,
    )
    items = await RecalculationProposalResponse.for_proposals(application, page.items)
    return Page.from_domain(PageResult(tuple(items), page.total, page.next, page.prev))


@get(
    "/source/{message_id:int}",
    operation_id="submission_revision_history",
    security=[WEB, DEVICE],
    opt=_READ,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "proposals": Provide(recalculation_proposals, sync_to_thread=False),
    },
)
@private_response
async def history(
    message_id: FromPath[Snowflake],
    caller: CurrentCaller,
    proposals: Proposals,
    application: Application,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
    offset: OffsetParam = None,
    page_size: PageSizeParam = 20,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Page[RecalculationProposalResponse]:
    """List recalculation proposals for a source message after checking the caller's access."""
    caller.require_account_id()
    page = await proposals.list_for_source(
        message_id, sort=sort, selector=resolve_selector(offset=offset, cursor=cursor), page_size=page_size
    )
    items = await RecalculationProposalResponse.for_proposals(application, page.items)
    return Page.from_domain(PageResult(tuple(items), page.total, page.next, page.prev))


@get(
    "/{proposal_id:uuid}",
    operation_id="submission_revision_get",
    security=[WEB, DEVICE],
    opt=_READ,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "proposals": Provide(recalculation_proposals, sync_to_thread=False),
    },
)
async def get_proposal(
    proposal_id: FromPath[UUID],
    caller: CurrentCaller,
    proposals: Proposals,
    application: Application,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> RecalculationProposalResponse:
    """Return a recalculation proposal after checking the caller's access."""
    caller.require_account_id()
    return (await RecalculationProposalResponse.for_proposals(application, [await proposals.get(proposal_id)]))[0]


@post(
    "/{proposal_id:uuid}/match",
    operation_id="submission_revision_match",
    security=[WEB_WRITE, DEVICE],
    opt=_WRITE,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "proposals": Provide(recalculation_proposals, sync_to_thread=False),
    },
)
async def match_proposal(
    proposal_id: FromPath[UUID],
    data: JSONBody[RecalculationMatchRequest],
    caller: CurrentCaller,
    proposals: Proposals,
    application: Application,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> RecalculationProposalResponse:
    """Match a proposal to a source-linked build and capture the diff for review.

    With renew set, create a new proposal and retain the previous review.
    """
    caller.require_account_id()
    proposal = await proposals.match(proposal_id, data.build_id, renew=data.renew)
    return (await RecalculationProposalResponse.for_proposals(application, [proposal]))[0]


@post(
    "/{proposal_id:uuid}/approve",
    operation_id="submission_revision_approve",
    security=[WEB_WRITE, DEVICE],
    opt=_WRITE,
    status_code=200,
    dependencies={
        "_reservation": Provide(reserve_idempotent_request),
        "proposals": Provide(recalculation_proposals, sync_to_thread=False),
    },
)
async def approve_proposal(
    proposal_id: FromPath[UUID],
    caller: CurrentCaller,
    proposals: Proposals,
    application: Application,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> RecalculationProposalResponse:
    """Apply the reviewed diff if the build still matches its expected revision.

    An already applied proposal returns its existing approval result.
    """
    caller.require_account_id()
    return (await RecalculationProposalResponse.for_proposals(application, [await proposals.approve(proposal_id)]))[0]


router = Router(
    path="/submissions/revisions",
    tags=["submissions"],
    route_handlers=[list_proposals, history, get_proposal, match_proposal, approve_proposal],
)
