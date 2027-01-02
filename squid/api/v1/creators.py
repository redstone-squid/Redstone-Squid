"""Public people, the names builds credit, and suggestions about either."""

from dataclasses import dataclass
from typing import Annotated, override
from uuid import UUID

from litestar import Router, delete, get, post, put
from litestar.di import NamedDependency, Provide
from litestar.dto import DataclassDTO, DTOConfig
from litestar.params import FromPath, FromQuery, JSONBody, QueryParameter, SkipValidation
from litestar.typing import FieldDefinition

from squid.api.contract import ANONYMOUS, DEVICE, WEB, WEB_WRITE, browser_only, contract, transport_only
from squid.api.dependencies import (
    Application,
    BuildQueries,
    CatalogueStatistics,
    Creators,
    CurrentCaller,
    get_build_queries,
    get_catalogue_stats,
    get_creators,
)
from squid.api.errors import responses
from squid.api.idempotency import reserve_idempotent_request
from squid.api.pagination import CursorParam, ListResponse, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.security import requires
from squid.api.v1.browser_views import BrowserViews
from squid.api.v1.schemas.creators import (
    CreatorSuggestionDetail,
    CreatorVisibility,
    CreditedNameDetail,
    DecisionInput,
    HandleVisibility,
    MergeAnswer,
    OtherHandle,
    SuggestionInput,
)
from squid.core.builds.domain import BuildListFilters
from squid.core.builds.domain.credits import CreditRole
from squid.core.catalogue.application import CreatorStats
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.collections.service import CollectionSummary
from squid.core.creators.domain.profiles import PublicCreatorProfile
from squid.core.creators.errors import CreatorNotFoundError, CreditedNameNotFoundError
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_CLAIM_APPROVE,
    ACCOUNT_CLAIM_LIST,
    ACCOUNT_CLAIM_REJECT,
    ACCOUNT_PROFILE_MODERATE,
    ACCOUNT_SELF_MANAGE,
    ACCOUNT_SELF_READ,
)


@get(
    "/{name_id:int}",
    responses=responses(404, 422, 503),
    operation_id="credited_name_get",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def get_credited_name(name_id: FromPath[int], creators: Creators, caller: CurrentCaller) -> CreditedNameDetail:
    """Return a name that builds credit. Its summary says who owns those credits."""
    alias = await creators.get_credited_name(name_id)
    if alias is None:
        raise CreditedNameNotFoundError(name_id)
    return CreditedNameDetail.from_domain(alias)


@get(
    "/lookup",
    responses=responses(404, 422, 503),
    operation_id="credited_name_lookup",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def look_up_credited_name(
    name: Annotated[str, QueryParameter(min_length=1, max_length=255)], creators: Creators, caller: CurrentCaller
) -> CreditedNameDetail:
    """Find a credited name, ignoring case and Unicode spelling differences."""
    alias = await creators.get_credited_name(name)
    if alias is None:
        raise CreditedNameNotFoundError(name)
    return CreditedNameDetail.from_domain(alias)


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
    operation_id="credited_name_summary",
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def credited_name_summary(
    name: Annotated[str, QueryParameter(min_length=1, max_length=255)],
    creators: Creators,
    build_queries: BuildQueries,
    statistics: CatalogueStatistics,
    caller: CurrentCaller,
) -> CreditedNameSummary:
    """Summarize the approved builds crediting this name, who owns those credits, and what the caller has claimed."""
    alias = await creators.get_credited_name(name)
    if alias is None:
        raise CreditedNameNotFoundError(name)
    stats = await statistics.creator_stats(BuildListFilters(creator_name_ids=(alias.id,)))
    ownership = await creators.credit_ownership(alias.id)
    builds = {
        mention.build_id: CreditedBuild(mention.build_id, mention.catalogue_name)
        for mention in await build_queries.get_public_mentions([credit.build_id for credit in ownership.unlinked])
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


class PublicCreatorDTO(DataclassDTO[PublicCreatorProfile]):
    """The service's visibility-filtered profile under the public API's field names."""

    __schema_name__ = "PublicCreatorDetail"

    config = DTOConfig(rename_fields={"public_id": "id", "canonical_public_id": "canonical_id"})

    @classmethod
    @override
    def detect_nested_field(cls, field_definition: FieldDefinition) -> bool:
        # The nested dataclasses already contain only public fields. Keeping them native also
        # avoids Litestar's process-global nested DTO schema-name counter.
        return False


@get(
    "/{creator_id:uuid}",
    responses=responses(404, 422, 503),
    operation_id="creator_get",
    return_dto=PublicCreatorDTO,
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_creator(
    creator_id: FromPath[UUID], creators: Creators, application: Application, caller: CurrentCaller
) -> PublicCreatorProfile:
    """Return a creator's page. `canonical_id` differs from `id` when the page was merged into another."""
    profile = await creators.get_public_profile(creator_id)
    if profile is None:
        raise CreatorNotFoundError(creator_id)
    return await BrowserViews(application, caller).creator(profile)


@get(
    "/{creator_id:uuid}/collections",
    operation_id="creator_collections",
    security=[ANONYMOUS, WEB, DEVICE],
    opt=contract(cli=transport_only()),
    responses=responses(400, 422, 503),
    response_class=ListResponse,
)
async def public_collections(
    creator_id: FromPath[UUID],
    application: Application,
    caller: CurrentCaller,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
) -> Page[CollectionSummary]:
    """Page public collections by last edit. Hidden profiles return an empty page."""
    include_private = caller.account_id is not None and await caller.allows(application.permissions, ACCOUNT_SELF_READ)
    selector = resolve_selector(offset=offset, cursor=cursor, sort=sort)
    return Page.from_domain(
        await application.collections.list_public(creator_id, selector, page_size, include_private=include_private)
    )


@get(
    "/{creator_id:uuid}/stats",
    operation_id="creator_stats",
    responses=responses(404, 503),
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def creator_stats(
    creator_id: FromPath[UUID], creators: Creators, statistics: CatalogueStatistics, caller: CurrentCaller
) -> CreatorStats:
    """Summarize the builds publicly attributed to a creator, following merges."""
    await creators.resolve(creator_id)
    return await statistics.creator_stats(BuildListFilters(public_account_ids=(creator_id,)))


@get(
    "/{creator_id:uuid}/history",
    operation_id="creator_history",
    responses=responses(400, 404, 422, 503),
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def creator_history(
    creator_id: FromPath[UUID],
    creators: Creators,
    caller: CurrentCaller,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
) -> Page[CreatorSuggestionDetail]:
    """Page the approved changes to a creator, newest first, with who suggested and approved each."""
    page = await creators.history(
        creator_id,
        selector=resolve_selector(offset=offset, cursor=cursor, sort=ChronologicalSort.NEWEST),
        page_size=page_size,
    )
    return Page.from_domain(page, CreatorSuggestionDetail.from_review)


@get(
    "/{creator_id:uuid}/handles",
    operation_id="creator_handles",
    security=[WEB, DEVICE],
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    responses=responses(401, 403, 404, 503),
    response_headers={"Cache-Control": "private, no-store"},
    opt=contract(cli=transport_only()),
)
async def creator_handles(creator_id: FromPath[UUID], creators: Creators, caller: CurrentCaller) -> list[OtherHandle]:
    """List every handle on your own page or, for staff, an unclaimed one, including those only staff see."""
    return [OtherHandle.from_row(row) for row in await creators.managed_handles(creator_id)]


@put(
    "/{creator_id:uuid}/visibility",
    operation_id="creator_visibility_set",
    status_code=204,
    security=[WEB_WRITE],
    guards=[requires(ACCOUNT_PROFILE_MODERATE)],
    responses=responses(401, 403, 404, 409, 422, 503),
    opt=contract(cli=browser_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def set_creator_visibility(
    creator_id: FromPath[UUID],
    data: JSONBody[CreatorVisibility],
    creators: Creators,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> None:
    """Hide or show a page nobody has claimed. Its names stay on builds without leading to it."""
    await creators.set_hidden(creator_id, hidden=data.hidden)


@put(
    "/{creator_id:uuid}/handles/{handle_id:int}",
    operation_id="creator_handle_visibility",
    status_code=204,
    security=[WEB_WRITE],
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    responses=responses(401, 403, 404, 409, 422, 503),
    opt=contract(cli=browser_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def set_handle_visibility(
    creator_id: FromPath[UUID],
    handle_id: FromPath[int],
    data: JSONBody[HandleVisibility],
    creators: Creators,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> None:
    """Choose whether everyone or only staff see a handle on your page, or as staff on an unclaimed one."""
    await creators.show_handle(creator_id, handle_id, public=data.public)


@delete(
    "/{creator_id:uuid}/handles/{handle_id:int}",
    operation_id="creator_handle_forget",
    status_code=204,
    security=[WEB_WRITE],
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    responses=responses(401, 403, 404, 409, 422, 503),
    opt=contract(cli=browser_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def forget_handle(
    creator_id: FromPath[UUID],
    handle_id: FromPath[int],
    creators: Creators,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> None:
    """Remove a handle because the person asked. It disappears from the history and cannot be suggested again."""
    await creators.forget_handle(creator_id, handle_id)


@get(
    "/suggestions",
    operation_id="creator_suggestion_queue",
    security=[WEB, DEVICE],
    guards=[requires(ACCOUNT_CLAIM_LIST)],
    responses=responses(400, 401, 403, 422, 503),
    response_headers={"Cache-Control": "private, no-store"},
    opt=contract(cli=transport_only()),
)
async def suggestion_queue(
    creators: Creators,
    caller: CurrentCaller,
    build_id: FromQuery[int | None] = None,
    suggestion_id: FromQuery[int | None] = None,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.OLDEST,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
) -> Page[CreatorSuggestionDetail]:
    """Page suggestions awaiting staff, oldest first, with what staff need to settle each."""
    page = await creators.queue(
        build_id=build_id,
        suggestion_id=suggestion_id,
        selector=resolve_selector(offset=offset, cursor=cursor, sort=sort),
        page_size=page_size,
    )
    return Page.from_domain(page, CreatorSuggestionDetail.from_review)


@post(
    "/suggestions",
    operation_id="creator_suggest",
    status_code=201,
    security=[WEB_WRITE, DEVICE],
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    response_headers={"Cache-Control": "private, no-store"},
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def suggest_change(
    data: JSONBody[SuggestionInput],
    creators: Creators,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> CreatorSuggestionDetail:
    """Suggest a change to a creator, a new creator, or that two pages are one person. Staff settle it."""
    decision = None if data.decision is None else data.decision.to_domain()
    return CreatorSuggestionDetail.from_review(
        await creators.suggest(data.creator_id, data.to_domain(), decision=decision)
    )


@post(
    "/suggestions/{suggestion_id:int}/approve",
    operation_id="creator_suggestion_approve",
    status_code=200,
    security=[WEB_WRITE, DEVICE],
    guards=[requires(ACCOUNT_CLAIM_APPROVE)],
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    response_headers={"Cache-Control": "private, no-store"},
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def approve_suggestion(
    suggestion_id: FromPath[int],
    data: JSONBody[DecisionInput],
    creators: Creators,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> CreatorSuggestionDetail:
    """Approve the chosen handles and credits, and the name, removals or merge, and close the suggestion."""
    return CreatorSuggestionDetail.from_review(await creators.approve(suggestion_id, data.to_domain()))


@post(
    "/suggestions/{suggestion_id:int}/reject",
    operation_id="creator_suggestion_reject",
    status_code=200,
    security=[WEB_WRITE, DEVICE],
    guards=[requires(ACCOUNT_CLAIM_REJECT)],
    responses=responses(401, 403, 404, 409, 503),
    response_headers={"Cache-Control": "private, no-store"},
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def reject_suggestion(
    suggestion_id: FromPath[int],
    creators: Creators,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> CreatorSuggestionDetail:
    """Close a suggestion without changing anything."""
    return CreatorSuggestionDetail.from_review(await creators.reject(suggestion_id))


@post(
    "/suggestions/{suggestion_id:int}/undo",
    operation_id="creator_merge_undo",
    status_code=200,
    security=[WEB_WRITE, DEVICE],
    guards=[requires(ACCOUNT_CLAIM_APPROVE)],
    responses=responses(401, 403, 404, 409, 503),
    response_headers={"Cache-Control": "private, no-store"},
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def undo_merge(
    suggestion_id: FromPath[int],
    creators: Creators,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> CreatorSuggestionDetail:
    """Undo an approved merge. The merged page returns with the handles and credits it had."""
    return CreatorSuggestionDetail.from_review(await creators.undo_merge(suggestion_id))


@post(
    "/suggestions/{suggestion_id:int}/answer",
    operation_id="creator_merge_answer",
    status_code=200,
    security=[WEB_WRITE, DEVICE],
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    responses=responses(401, 403, 404, 409, 422, 503),
    response_headers={"Cache-Control": "private, no-store"},
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def answer_merge(
    suggestion_id: FromPath[int],
    data: JSONBody[MergeAnswer],
    creators: Creators,
    caller: CurrentCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> CreatorSuggestionDetail:
    """Say whether another page is also yours, from `/accounts/me/merge-suggestions`."""
    return CreatorSuggestionDetail.from_review(await creators.answer_merge(suggestion_id, same_person=data.same_person))


creators_router = Router(
    path="/creators",
    tags=["creators"],
    dependencies={
        "creators": Provide(get_creators, sync_to_thread=False),
        "statistics": Provide(get_catalogue_stats, sync_to_thread=False),
    },
    route_handlers=[
        get_creator,
        public_collections,
        creator_stats,
        creator_history,
        creator_handles,
        set_creator_visibility,
        set_handle_visibility,
        forget_handle,
        suggestion_queue,
        suggest_change,
        approve_suggestion,
        reject_suggestion,
        undo_merge,
        answer_merge,
    ],
)

credited_names_router = Router(
    dependencies={
        "creators": Provide(get_creators, sync_to_thread=False),
        "build_queries": Provide(get_build_queries, sync_to_thread=False),
        "statistics": Provide(get_catalogue_stats, sync_to_thread=False),
    },
    path="/credited-names",
    tags=["creators"],
    route_handlers=[get_credited_name, look_up_credited_name, credited_name_summary],
)
