"""Public creator credit routes."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from litestar import Router, get, post
from litestar.di import NamedDependency, Provide
from litestar.params import FromPath, FromQuery, JSONBody, QueryParameter, SkipValidation

from squid.api.contract import ANONYMOUS, DEVICE, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import (
    Accounts,
    BuildQueries,
    CatalogueStatistics,
    CurrentCaller,
    get_accounts,
    get_build_queries,
    get_catalogue_stats,
)
from squid.api.errors import responses
from squid.api.idempotency import reserve_idempotent_request
from squid.api.pagination import CursorParam, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.security import requires
from squid.api.v1.schemas.creators import (
    CreatorAliasDetail,
    CreditClaimApproval,
    CreditClaimDetail,
    CreditClaimReview,
)
from squid.core.accounts.errors import CreatorAliasNotFoundError
from squid.core.builds.domain import BuildListFilters
from squid.core.builds.domain.credits import CreditRole
from squid.core.catalogue.application import CreatorStats
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_CLAIM_APPROVE,
    ACCOUNT_CLAIM_LIST,
    ACCOUNT_CLAIM_REJECT,
    ACCOUNT_SELF_MANAGE,
)


@get(
    "/{alias_id:int}",
    responses=responses(404, 422, 503),
    operation_id="creator_alias_get",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def get_creator_alias(alias_id: FromPath[int], accounts: Accounts, caller: CurrentCaller) -> CreatorAliasDetail:
    """Return a creator credit without exposing its linked account."""
    alias = await accounts.get_creator_alias(alias_id, context=caller.context())
    if alias is None:
        raise CreatorAliasNotFoundError(alias_id)
    return CreatorAliasDetail.from_domain(alias)


@get(
    "/lookup",
    responses=responses(404, 422, 503),
    operation_id="creator_alias_lookup",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def look_up_creator_alias(
    name: Annotated[str, QueryParameter(min_length=1, max_length=255)], accounts: Accounts, caller: CurrentCaller
) -> CreatorAliasDetail:
    """Find a creator credit by name, ignoring case and Unicode spelling differences."""
    alias = await accounts.get_creator_alias(name, context=caller.context())
    if alias is None:
        raise CreatorAliasNotFoundError(name)
    return CreatorAliasDetail.from_domain(alias)


@dataclass(frozen=True, slots=True)
class CreditedBuild:
    id: int
    catalogue_name: CatalogueName


@dataclass(frozen=True, slots=True)
class UnlinkedCreditDetail:
    """A credit no account owns yet, which the viewer may claim."""

    credit_id: UUID
    role: CreditRole
    build: CreditedBuild


@dataclass(frozen=True, slots=True)
class CreditedNameOwnerDetail:
    """A creator owning some credits under the name, with how many builds those cover."""

    account_id: UUID
    name: str
    avatar_url: str | None
    build_count: int


@dataclass(frozen=True, slots=True)
class CreditedNameViewer:
    pending_credit_ids: tuple[UUID, ...]
    """Credits under this name that the viewer's pending claims cover."""


@dataclass(frozen=True, slots=True)
class CreditedNameSummary:
    id: int
    name: str
    stats: CreatorStats
    owners: tuple[CreditedNameOwnerDetail, ...]
    """Visible creators owning some credits under the name, most builds first."""
    unlinked_credits: tuple[UnlinkedCreditDetail, ...]
    """Credits without an owner, newest build first."""
    unattributed_builds: int
    """Builds whose credit under the name has no public owner: unowned or owned by a hidden profile."""
    viewer: CreditedNameViewer | None


@get(
    "/summary",
    responses=responses(404, 422, 503),
    operation_id="creator_name_summary",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def creator_name_summary(
    name: Annotated[str, QueryParameter(min_length=1, max_length=255)],
    accounts: Accounts,
    build_queries: BuildQueries,
    statistics: CatalogueStatistics,
    caller: CurrentCaller,
) -> CreditedNameSummary:
    """Summarize the approved builds crediting this name, who owns those credits, and what the caller has claimed."""
    alias = await accounts.get_creator_alias(name, context=caller.context())
    if alias is None:
        raise CreatorAliasNotFoundError(name)
    context = caller.context()
    stats = await statistics.creator_stats(BuildListFilters(creator_name_ids=(alias.id,)), context=context)
    ownership = await accounts.credit_ownership(alias.id, context=context)
    builds = {
        mention.build_id: CreditedBuild(mention.build_id, mention.catalogue_name)
        for mention in await build_queries.get_public_mentions(
            [credit.build_id for credit in ownership.unlinked], context=context
        )
    }
    return CreditedNameSummary(
        alias.id,
        alias.name,
        stats,
        tuple(
            CreditedNameOwnerDetail(owner.account_id, owner.name, owner.avatar_url, owner.build_count)
            for owner in ownership.owners
        ),
        tuple(
            UnlinkedCreditDetail(credit.credit_id, credit.role, builds[credit.build_id])
            for credit in ownership.unlinked
            if credit.build_id in builds
        ),
        ownership.unattributed_build_count,
        None if caller.account_id is None else CreditedNameViewer(tuple(sorted(ownership.pending_credit_ids, key=str))),
    )


@post(
    "/{alias_id:int}/claims",
    operation_id="creator_credit_claim",
    response_headers={"Cache-Control": "private, no-store"},
    security=[WEB_WRITE, DEVICE],
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def claim_credits(
    alias_id: FromPath[int],
    accounts: Accounts,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> CreditClaimDetail:
    """Request attribution for every published credit under this name that the caller doesn't own.

    A moderator reviews the request and may approve only some of its credits.
    """
    name = await accounts.get_creator_alias(alias_id, context=caller.context())
    if name is None:
        raise CreatorAliasNotFoundError(alias_id)
    claim = await accounts.request_alias_claim(name.name, context=caller.context())
    return CreditClaimDetail.from_claim(claim)


@get(
    "/",
    operation_id="credit_claim_queue",
    security=[WEB, DEVICE],
    guards=[requires(ACCOUNT_CLAIM_LIST)],
    responses=responses(400, 401, 403, 422, 503),
    opt=contract(cli=transport_only()),
)
async def claim_queue(
    accounts: Accounts,
    caller: CurrentCaller,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.OLDEST,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
) -> Page[CreditClaimReview]:
    """List pending credit claims oldest first, with the claimant's identities and each credit's build and owner."""
    page = await accounts.claim_review_page(
        context=caller.context(),
        selector=resolve_selector(offset=offset, cursor=cursor, sort=sort),
        page_size=page_size,
    )
    return Page.from_domain(page, CreditClaimReview.from_review)


@post(
    "/{claim_id:int}/approve",
    operation_id="credit_claim_approve",
    status_code=200,
    security=[WEB_WRITE, DEVICE],
    guards=[requires(ACCOUNT_CLAIM_APPROVE)],
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def approve_claim(
    claim_id: FromPath[int],
    data: JSONBody[CreditClaimApproval],
    accounts: Accounts,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> CreditClaimDetail:
    """Approve selected credits and close the request."""
    return CreditClaimDetail.from_claim(
        await accounts.approve_alias_claim(
            claim_id, context=caller.context(), credit_ids=data.credit_ids, reassign=data.reassign
        )
    )


@post(
    "/{claim_id:int}/reject",
    operation_id="credit_claim_reject",
    status_code=200,
    security=[WEB_WRITE, DEVICE],
    guards=[requires(ACCOUNT_CLAIM_REJECT)],
    responses=responses(401, 403, 404, 409, 503),
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def reject_claim(
    claim_id: FromPath[int],
    accounts: Accounts,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> CreditClaimDetail:
    """Close a claim without assigning its credits."""
    return CreditClaimDetail.from_claim(await accounts.reject_alias_claim(claim_id, context=caller.context()))


claims_router = Router(
    path="/claims",
    opt={"x-squid-private-response": True},
    tags=["creators"],
    dependencies={"accounts": Provide(get_accounts, sync_to_thread=False)},
    route_handlers=[claim_queue, approve_claim, reject_claim],
)

router = Router(
    dependencies={
        "accounts": Provide(get_accounts, sync_to_thread=False),
        "build_queries": Provide(get_build_queries, sync_to_thread=False),
        "statistics": Provide(get_catalogue_stats, sync_to_thread=False),
    },
    path="/creator-aliases",
    tags=["creators"],
    route_handlers=[get_creator_alias, look_up_creator_alias, creator_name_summary, claim_credits],
)
