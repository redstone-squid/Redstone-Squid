"""Showcase tag proposals, the review of tag names builds hold, and restriction alias edits."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from litestar import get, post
from litestar.di import NamedDependency, Provide
from litestar.handlers import HTTPRouteHandler
from litestar.params import FromPath, FromQuery, JSONBody, SkipValidation
from pydantic import BaseModel, Field, StringConstraints

from squid.api.contract import DEVICE, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import Application, CurrentCaller
from squid.api.errors import responses
from squid.api.idempotency import edit_operation_id, reserve_edit_request, reserve_idempotent_request
from squid.api.pagination import CursorParam, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.private_responses import private_response
from squid.api.security import requires
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.application.tag_review import MappingResult, OneOffName, ReviewedName
from squid.core.builds.application.tag_suggestions import PostExcerpt
from squid.core.builds.domain.community import CommunityTag, TagUse
from squid.core.builds.domain.tags import UnresolvedTagKind
from squid.core.builds.history import HistoryActor
from squid.core.edits.domain import EditCommand, EditTarget, Revision
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.domain.catalogue import (
    RESTRICTION_ALIAS_CREATE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_ARCHIVE,
    TAG_PROPOSAL_LIST,
    TAG_PROPOSAL_REJECT,
)
from squid.core.permissions.domain.models import PermissionNode
from squid.core.tags.application import TagProposal
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    AliasValues,
    ModerationValues,
    ProposalValues,
)
from squid.core.tags.domain import TagModerationStatus, TagValueType
from squid.core.versions.domain import Edition


class TagProposalRequest(BaseModel):
    edition: Edition | None = None
    name: str
    value_type: Literal["numeric", "boolean", "text"]
    query_name: str | None = None


class TagRevisionRequest(BaseModel):
    revision: int = Field(ge=1)


class TagAliasRequest(TagRevisionRequest):
    alias: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class TagEditResponse(BaseModel):
    id: int
    revision: int


class PreviousMeaning(BaseModel):
    revision: int
    name: str
    description: str | None
    until: str


class TagProposalDetail(TagEditResponse):
    description: str | None = None
    previous_meanings: list[PreviousMeaning] = Field(default_factory=list)
    edition: Edition | None
    name: str
    query_name: str | None
    value_type: TagValueType
    status: TagModerationStatus
    created_at: datetime
    proposer: HistoryActor | None
    """Moderators see the proposer's private name. Null when the proposing account is gone."""

    @classmethod
    def from_domain(cls, proposal: TagProposal) -> TagProposalDetail:
        tag = proposal.definition
        return cls(
            id=tag.id,
            revision=tag.revision,
            name=tag.display_name,
            query_name=tag.query_name,
            value_type=tag.value_type,
            edition=tag.edition,
            status=tag.moderation_status,
            created_at=tag.created_at.to_stdlib(),
            proposer=proposal.proposer,
            description=tag.description,
            previous_meanings=[PreviousMeaning.model_validate(item) for item in tag.previous_meanings],
        )


class ReviewedNameView(BaseModel):
    kind: UnresolvedTagKind
    name: str
    builds: int
    """How many builds hold the name; 0 for a proposal no build names yet."""
    examples: list[PublicBuildSummary]
    """Up to three builds holding the name, newest first."""
    proposal: TagProposalDetail | None
    """The pending showcase proposal of this name, if a member proposed it."""

    @classmethod
    def from_domain(cls, row: ReviewedName, summaries: dict[int, PublicBuildSummary]) -> ReviewedNameView:
        return cls(
            kind=row.kind,
            name=row.name,
            builds=row.builds,
            examples=[summaries[build_id] for build_id in row.examples if build_id in summaries],
            proposal=None if row.proposal is None else TagProposalDetail.from_domain(row.proposal),
        )


class OneOffNameView(BaseModel):
    kind: UnresolvedTagKind
    name: str
    build: PublicBuildSummary
    suggestions: list[str]
    """Keys of the approved tags the name may mean, closest first. Often wrong, so don't apply one unasked."""
    excerpt: PostExcerpt | None
    """Where the build's post uses the name, or null when it doesn't."""

    @classmethod
    def from_domain(cls, row: OneOffName, build: PublicBuildSummary) -> OneOffNameView:
        return cls(kind=row.kind, name=row.name, build=build, suggestions=list(row.suggestions), excerpt=row.excerpt)


class ApproveNameRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    proposal: TagEditResponse | None = None
    """The pending proposal of this name as shown, so one changed since is refused."""


class MapNameRequest(BaseModel):
    kind: UnresolvedTagKind
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    tag_key: str
    """The approved tag's `key`."""


class DropNameRequest(BaseModel):
    kind: UnresolvedTagKind
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class MappingResponse(BaseModel):
    changed: list[int]
    """Builds that now hold the decision."""
    failed: list[int]
    """Builds that could not change, such as for an edition conflict."""

    @classmethod
    def from_domain(cls, result: MappingResult) -> MappingResponse:
        return cls(changed=list(result.mapped), failed=list(result.failed))


@get(
    "/review",
    responses=responses(400, 401, 403, 422),
    operation_id="tag_review_list",
    security=[WEB, DEVICE],
    guards=[requires(TAG_PROPOSAL_LIST)],
    opt=contract(cli=transport_only(), scopes=(TAG_PROPOSAL_LIST.name,)),
)
@private_response
async def list_review(
    application: Application,
    caller: CurrentCaller,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
) -> Page[ReviewedNameView]:
    """Page the tag names waiting on staff, most builds first.

    Each is a name several builds hold that matches no tag, a pending showcase proposal, or both.
    """
    caller.require_account_id()
    page = await application.tag_review.page(resolve_selector(offset=offset), page_size)
    ids = [build_id for row in page.items for build_id in row.examples]
    summaries = {summary.id: summary for summary in await application.build_queries.get_summaries(ids)}
    return Page[ReviewedNameView].from_domain(page, lambda row: ReviewedNameView.from_domain(row, summaries))


@get(
    "/review/one-off",
    responses=responses(400, 401, 403, 422),
    operation_id="tag_review_one_offs",
    security=[WEB, DEVICE],
    guards=[requires(TAG_PROPOSAL_LIST)],
    opt=contract(cli=transport_only(), scopes=(TAG_PROPOSAL_LIST.name,)),
)
@private_response
async def list_one_offs(
    application: Application,
    caller: CurrentCaller,
    suggested: FromQuery[bool | None] = None,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
) -> Page[OneOffNameView]:
    """Page the names that match no tag and that only one build holds, newest build first.

    `suggested` keeps only the names with a suggested tag, or only those without one.
    """
    caller.require_account_id()
    page = await application.tag_review.one_offs(resolve_selector(offset=offset), page_size, suggested=suggested)
    builds = {
        build.id: build for build in await application.build_queries.get_summaries([row.build_id for row in page.items])
    }
    return Page[OneOffNameView].from_domain(
        page.with_items(row for row in page.items if row.build_id in builds),
        lambda row: OneOffNameView.from_domain(row, builds[row.build_id]),
    )


def _review_route(action: str, permission: PermissionNode) -> HTTPRouteHandler:
    return post(
        f"/review/{action}",
        operation_id=f"tag_review_{action}",
        status_code=200,
        responses=responses(400, 401, 403, 409, 412, 422),
        security=[WEB_WRITE, DEVICE],
        opt=contract(cli=transport_only(), scopes=(permission.name,)),
        guards=[requires(permission)],
        dependencies={"_reservation": Provide(reserve_idempotent_request)},
    )


@_review_route("approve", TAG_PROPOSAL_APPROVE)
async def approve_name(
    data: JSONBody[ApproveNameRequest],
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
) -> MappingResponse:
    """Publish a showcase tag of this name and give it to every build holding the name.

    Approves the pending proposal when one is sent, maps the builds when a tag of that name is
    already approved, and otherwise creates the tag."""
    caller.require_account_id()
    proposal = None if data.proposal is None else Revision(EditTarget.tag(data.proposal.id), data.proposal.revision)
    return MappingResponse.from_domain(await application.tag_review.approve(data.name, proposal))


@_review_route("map", TAG_PROPOSAL_APPROVE)
async def map_name(
    data: JSONBody[MapNameRequest],
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
) -> MappingResponse:
    """Give every build holding the name an approved tag of the same kind instead.

    A restriction name also becomes an alias, and a pending proposal of the name is rejected."""
    caller.require_account_id()
    return MappingResponse.from_domain(await application.tag_review.map(data.kind, data.name, data.tag_key))


@_review_route("drop", TAG_PROPOSAL_REJECT)
async def drop_name(
    data: JSONBody[DropNameRequest],
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
) -> MappingResponse:
    """Take the name off every build holding it, and reject a pending proposal of the name."""
    caller.require_account_id()
    return MappingResponse.from_domain(await application.tag_review.drop(data.kind, data.name))


@get(
    "/proposals",
    responses=responses(400, 401, 403, 422),
    operation_id="tag_proposals_list",
    security=[WEB, DEVICE],
    guards=[requires(TAG_PROPOSAL_LIST)],
    opt=contract(cli=transport_only(), scopes=(TAG_PROPOSAL_LIST.name,)),
)
@private_response
async def list_proposals(
    application: Application,
    caller: CurrentCaller,
    status: FromQuery[TagModerationStatus] = TagModerationStatus.PENDING,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.OLDEST,
    page_size: PageSizeParam = 20,
    cursor: CursorParam = None,
    offset: OffsetParam = None,
) -> Page[TagProposalDetail]:
    """Page showcase proposals in the selected moderation state."""
    caller.require_account_id()
    page = await application.tags.proposal_page(
        status, selector=resolve_selector(cursor=cursor, offset=offset, sort=sort), page_size=page_size
    )
    return Page[TagProposalDetail].from_domain(page, TagProposalDetail.from_domain)


@post(
    "/proposals",
    operation_id="tag_proposal_create",
    responses=responses(400, 401, 403, 409, 422),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def create_proposal(
    data: JSONBody[TagProposalRequest],
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
) -> TagEditResponse:
    """Request a structured measurement for staff review."""
    caller.require_account_id()
    values = ProposalValues.request(
        data.name, TagValueType(data.value_type), edition=data.edition, query_name=data.query_name
    )
    identity = await application.tags.reserve_identity()
    result = await application.edits.execute(
        EditCommand(PROPOSAL_EDIT, (Revision(EditTarget.tag(identity), 0),), values.edit_values())
    )
    return TagEditResponse(id=identity, revision=result.outcome.revisions[0].value)


_EDIT_DEPS = {
    "_reservation": Provide(reserve_edit_request),
    "operation_id": Provide(edit_operation_id, sync_to_thread=False),
}


def moderation_route(action: str, status: TagModerationStatus, permission: PermissionNode) -> HTTPRouteHandler:
    @post(
        f"/proposals/{{tag_id:int}}/{action}",
        operation_id=f"tag_proposal_{action}",
        status_code=200,
        responses=responses(400, 401, 403, 404, 409, 412, 422),
        security=[WEB_WRITE, DEVICE],
        opt=contract(cli=transport_only(), scopes=(permission.name,)),
        guards=[requires(permission)],
        dependencies=_EDIT_DEPS,
    )
    async def moderate(
        tag_id: FromPath[int],
        data: JSONBody[TagRevisionRequest],
        application: Application,
        caller: CurrentCaller,
        operation_id: NamedDependency[SkipValidation[UUID]],
    ) -> TagEditResponse:
        caller.require_account_id()
        result = await application.edits.execute(
            EditCommand(
                MODERATION_EDIT,
                (Revision(EditTarget.tag(tag_id), data.revision),),
                ModerationValues(status=status).edit_values(),
                operation_id,
            )
        )
        return TagEditResponse(id=tag_id, revision=result.outcome.revisions[0].value)

    return moderate


@post(
    "/proposals/{tag_id:int}/approve",
    operation_id="tag_proposal_approve",
    status_code=200,
    responses=responses(400, 401, 403, 404, 409, 412, 422),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only(), scopes=(TAG_PROPOSAL_APPROVE.name,)),
    guards=[requires(TAG_PROPOSAL_APPROVE)],
    dependencies=_EDIT_DEPS,
)
async def approve(
    tag_id: FromPath[int],
    data: JSONBody[TagRevisionRequest],
    application: Application,
    caller: CurrentCaller,
    operation_id: NamedDependency[SkipValidation[UUID]],
) -> TagEditResponse:
    """Publish a proposal, and give it to every build holding its name."""
    caller.require_account_id()
    await application.tag_review.approve_proposal(tag_id, data.revision, operation_id)
    tag = await application.tags.public_definition(tag_id)
    assert tag is not None
    return TagEditResponse(id=tag_id, revision=tag.revision)


reject = moderation_route("reject", TagModerationStatus.REJECTED, TAG_PROPOSAL_REJECT)
archive = moderation_route("archive", TagModerationStatus.ARCHIVED, TAG_PROPOSAL_ARCHIVE)


@post(
    "/{tag_id:int}/aliases",
    operation_id="tag_alias_create",
    responses=responses(400, 401, 403, 404, 409, 412, 422),
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only(), scopes=(RESTRICTION_ALIAS_CREATE.name,)),
    guards=[requires(RESTRICTION_ALIAS_CREATE)],
    dependencies=_EDIT_DEPS,
)
async def add_alias(
    tag_id: FromPath[int],
    data: JSONBody[TagAliasRequest],
    application: Application,
    caller: CurrentCaller,
    operation_id: NamedDependency[SkipValidation[UUID]],
) -> TagEditResponse:
    """Add an alternate name to an official restriction."""
    caller.require_account_id()
    result = await application.edits.execute(
        EditCommand(
            ALIAS_EDIT,
            (Revision(EditTarget.tag(tag_id), data.revision),),
            AliasValues(alias=data.alias).edit_values(),
            operation_id,
        )
    )
    return TagEditResponse(id=tag_id, revision=result.outcome.revisions[0].value)


class DefinitionRequest(TagRevisionRequest):
    name: str
    description: str


class Replacement(BaseModel):
    build_id: int = Field(gt=0)
    tags: list[int] = Field(max_length=5)


class ReassignmentRequest(TagRevisionRequest):
    merge_into: int | None = None
    choices: list[Replacement] = Field(default_factory=list, max_length=100)


@post(
    "/{tag_id:int}/definition",
    operation_id="community_tag_revise",
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only()),
    responses=responses(400, 401, 403, 404, 409, 422),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def revise_community(
    tag_id: FromPath[int],
    data: JSONBody[DefinitionRequest],
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
) -> TagEditResponse:
    """Creators can clarify their definitions. Staff can also rename tags."""
    caller.require_account_id()
    change = CommunityTag(" ".join(data.name.split()), data.description.strip())
    revision = await application.tag_review.revise_community(tag_id, data.revision, change)
    return TagEditResponse(id=tag_id, revision=revision)


@get(
    "/{tag_id:int}/uses",
    operation_id="community_tag_uses",
    security=[WEB, DEVICE],
    opt=contract(cli=transport_only(), scopes=(TAG_PROPOSAL_LIST.name,)),
    guards=[requires(TAG_PROPOSAL_LIST)],
    responses=responses(401, 403, 422),
    response_headers={"Cache-Control": "private, no-store"},
)
async def community_uses(tag_id: FromPath[int], application: Application, caller: CurrentCaller) -> list[TagUse]:
    """List assignments remaining to classify, including their provenance."""
    caller.require_account_id()
    return await application.tag_review.community_uses(tag_id)


@_review_route("reassign", TAG_PROPOSAL_ARCHIVE)
async def reassign_community(
    tag_id: FromQuery[int],
    data: JSONBody[ReassignmentRequest],
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
) -> TagEditResponse:
    """Merge into one tag or freeze and replace selected builds' assignments.

    Each choice maps a build ID to zero or more replacement tag IDs. Omit a build to defer it.
    """
    caller.require_account_id()
    return TagEditResponse(
        id=tag_id,
        revision=await application.tag_review.reassign_community(
            tag_id, data.revision, merge_into=data.merge_into, choices={row.build_id: row.tags for row in data.choices}
        ),
    )
