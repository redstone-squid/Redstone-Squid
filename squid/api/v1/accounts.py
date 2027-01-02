"""Account routes: the caller's own account, public profiles, and staff moderation."""

from typing import Annotated, override
from uuid import UUID

from litestar import Request, Response, Router, delete, get, patch, post, put
from litestar.di import NamedDependency, Provide
from litestar.dto import DataclassDTO, DTOConfig
from litestar.params import (
    FromPath,
    FromQuery,
    JSONBody,
    PathParameter,
    QueryParameter,
    SkipValidation,
)
from litestar.response import Stream
from litestar.typing import FieldDefinition
from msgspec import Meta
from whenever import Instant

from squid.api.contract import (
    ANONYMOUS,
    DEVICE,
    WEB,
    WEB_WRITE,
    browser_only,
    cli_command,
    contract,
    transport_only,
)
from squid.api.dependencies import (
    Accounts,
    Application,
    CatalogueStatistics,
    CurrentCaller,
    get_accounts,
    get_catalogue_stats,
)
from squid.api.errors import responses
from squid.api.exports import FormatParam, export_contract, export_response
from squid.api.idempotency import edit_operation_id, reserve_edit_request, reserve_idempotent_request
from squid.api.pagination import CursorParam, ListResponse, OffsetParam, Page, PageSizeParam, resolve_selector
from squid.api.revisions import (
    EDIT_ETAG,
    IfMatch,
    RequiredIfMatch,
    RevisionRequiredError,
    expected_revision,
    revision_etag,
)
from squid.api.security import Caller, requires
from squid.api.v1.auth import signed_out_response
from squid.api.v1.browser_views import BrowserViews
from squid.api.v1.schemas.accounts import (
    AccountDetail,
    BuildIndexingRequest,
    IdentityDetail,
    IdentityVisibilityRequest,
    MergeCodeDetail,
    MergeRequest,
    MinecraftIdentityRefresh,
    MinecraftLinkCodeRequest,
    MinecraftLinkPreview,
    MinecraftLinkRequest,
    ProfileEditorDetail,
    ProfileUpdateRequest,
)
from squid.api.v1.schemas.creators import CreditClaimDetail
from squid.core.accounts.application.edits import (
    PROFILE_CLEAR,
    PROFILE_EDIT,
    UNLINK_EDIT,
    VISIBILITY_EDIT,
    ProfileValues,
)
from squid.core.accounts.domain import AccountMerge, CreditRetention, MergePreview, PrivacyNoticeReceipt
from squid.core.accounts.errors import AccountIdentityNotFoundError, AccountNotFoundError
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildListFilters
from squid.core.catalogue.application import CreatorStats
from squid.core.collections.saved_filters import SavedFilterCreate, SavedFilterDetail, SavedFilterUpdate
from squid.core.collections.service import CollectionSummary
from squid.core.creators.domain.names import CreditedNameCount
from squid.core.creators.domain.profiles import PublicCreatorProfile
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, Revision
from squid.core.errors import AuthenticationError
from squid.core.exports import ExportFormat
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_IDENTITY_REFRESH,
    ACCOUNT_PROFILE_MODERATE,
    ACCOUNT_SELF_MANAGE,
    ACCOUNT_SELF_READ,
)
from squid.core.submissions.application.reviews import PortfolioBuild


class MergePreviewDTO(DataclassDTO[MergePreview]):
    """Show the absorbed account's public ID and what the merge would move."""

    __schema_name__ = "MergePreviewDetail"
    config = DTOConfig(
        include={"absorbed_public_account_id", "alias_names", "identity_count", "build_count"},
        rename_fields={"absorbed_public_account_id": "absorbed_account_id"},
    )


class AccountMergeDTO(DataclassDTO[AccountMerge]):
    """Expose public redirects while withholding the internal merged account IDs."""

    __schema_name__ = "AccountMergeDetail"
    config = DTOConfig(
        include={"surviving_public_account_id", "redirected_public_account_id"},
        rename_fields={
            "surviving_public_account_id": "surviving_account_id",
            "redirected_public_account_id": "redirected_account_id",
        },
    )


class PublicAccountDTO(DataclassDTO[PublicCreatorProfile]):
    """Expose the service's visibility-filtered profile with the public API's field names."""

    __schema_name__ = "PublicAccountDetail"

    config = DTOConfig(
        rename_fields={"public_id": "id", "canonical_public_id": "canonical_id"},
        include={
            "public_id",
            "viewer",
            "canonical_public_id",
            "hidden",
            "name",
            "display_name",
            "bio",
            "pronouns",
            "avatar_url",
            "joined_at",
            "aliases",
            "links",
            "identities",
        },
    )

    @classmethod
    @override
    def detect_nested_field(cls, field_definition: FieldDefinition) -> bool:
        # These service-owned leaf dataclasses already contain only public fields. Keeping
        # them native also avoids Litestar's process-global nested DTO schema-name counter.
        return False


AccountPath = Annotated[
    str,
    PathParameter(
        pattern=r"^(me|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$",
        description="A public account ID, or `me` for the caller's own account.",
    ),
]


async def resolve_account(account_id: AccountPath, accounts: Accounts, caller: CurrentCaller) -> int:
    """Resolve `me` or a public account ID in the path, following merge redirects."""
    if account_id == "me":
        if caller.account_id is None:
            raise AuthenticationError
        return caller.account_id
    return await accounts.resolve_public_id(UUID(account_id))


TargetAccount = NamedDependency[SkipValidation[int]]
UserCaller = NamedDependency[SkipValidation[Caller]]
ManageCaller = NamedDependency[SkipValidation[Caller]]


@get(
    "/me",
    responses=responses(401, 403, 404, 503),
    response_headers=[EDIT_ETAG],
    operation_id="account_get",
    security=[WEB],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_READ)],
)
async def get_me(accounts: Accounts, caller: UserCaller) -> Response[AccountDetail]:
    """Return the caller's account, linked identities, and profile.

    An account ID is required; the caller does not need a Discord identity.
    """
    if caller.account_id is None:
        raise AuthenticationError
    snapshot = await accounts.editor_snapshot(caller.account_id)
    content = AccountDetail.from_domain(snapshot.account, snapshot.profile)
    return Response(
        content, headers={"ETag": revision_etag(Revision(EditTarget.account(caller.account_id), content.revision))}
    )


@get(
    "/me/export",
    operation_id="account_export",
    security=[WEB],
    opt={**contract(cli=browser_only()), "responses": export_contract(archive=True)},
    responses=responses(401, 403, 422, 429, 503),
    guards=[requires(ACCOUNT_SELF_READ)],
    media_type="application/octet-stream",
)
async def export_me(
    application: Application,
    request: Request,
    caller: UserCaller,
    file_format: FormatParam = ExportFormat.JSON,
) -> Stream:
    """Download profile, identities, credits, claims, submissions, drafts, preferences and notice receipt.

    Sign in with the owning browser session. The JSON document or ZIP of CSV tables includes
    attachment references. Each download carries its schema version and generation time.
    """
    caller.browser_binding()
    download = await application.account_exports.download(file_format)
    return export_response(request, "account", download)


@delete(
    "/me",
    status_code=204,
    responses=responses(401, 403, 404, 409, 422, 503),
    operation_id="account_delete",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def delete_me(
    credits: FromQuery[CreditRetention],
    accounts: Accounts,
    caller: ManageCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[None]:
    """Delete the caller's account and sign out.

    Requires a browser sign-in from the last ten minutes; otherwise 403
    `RECENT_SIGN_IN_REQUIRED` asks the user to sign in again. Returns 409
    `ACCOUNT_DELETION_BLOCKED`, with counts in its context, while the account has
    submissions under review or votes it opened that are still open.

    Approved builds, ballots, and reviews stay, attributed to no one. `credits`
    either keeps the credited names as plain text or removes the credits. Offer
    `GET /accounts/me/export` first: nothing erased here can be recovered.
    """
    await accounts.delete_account(caller.recent_account_proof(), credits)
    return signed_out_response()


@put(
    "/me/discord-build-indexing",
    responses=responses(401, 403, 404, 503),
    response_headers=[EDIT_ETAG],
    operation_id="account_build_indexing_set",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def set_build_indexing(
    accounts: Accounts,
    caller: UserCaller,
    data: JSONBody[BuildIndexingRequest],
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[AccountDetail]:
    """Set automatic indexing for the caller's builds in participating Discord channels."""
    await accounts.set_discord_build_indexing(enabled=data.enabled)
    return await get_me.fn(accounts, caller)


@patch(
    "/me/profile",
    responses=responses(400, 401, 403, 404, 412, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="account_profile_update",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={
        "_reservation": Provide(reserve_edit_request),
        "operation_id": Provide(edit_operation_id, sync_to_thread=False),
    },
)
async def update_profile(
    data: JSONBody[ProfileUpdateRequest],
    accounts: Accounts,
    caller: ManageCaller,
    application: Application,
    operation_id: NamedDependency[SkipValidation[UUID]],
    if_match: IfMatch = None,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[ProfileEditorDetail]:
    """Edit the caller's own public profile.

    Partial: an omitted field is left alone and an explicit `null` clears it, so a client that
    only knows about some fields cannot wipe the ones it has never heard of.
    """
    response_headers: dict[str, str] = {}
    if caller.account_id is None:
        raise AuthenticationError
    await application.edits.execute(
        EditCommand(
            PROFILE_EDIT,
            (expected_revision(EditTarget.account(caller.account_id), if_match),),
            ProfileValues.patch(data.to_domain()),
            operation_id=operation_id,
        )
    )
    snapshot = await accounts.editor_snapshot(caller.account_id)
    response_headers["ETag"] = revision_etag(Revision(EditTarget.account(caller.account_id), snapshot.account.revision))
    return Response(
        content=ProfileEditorDetail.from_snapshot(snapshot),
        headers=response_headers,
        status_code=200,
    )


@get(
    "/me/identities",
    responses=responses(401, 403, 404, 503),
    response_headers=[EDIT_ETAG],
    operation_id="account_identity_list",
    security=[WEB],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_READ)],
)
async def list_identities(
    accounts: Accounts,
    caller: UserCaller,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.OLDEST,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 50,
) -> Response[Page[IdentityDetail]]:
    """List every identity linked to the caller's account, hidden ones included.

    Unfiltered by visibility on purpose: you can only unhide what you can see listed.
    """
    if caller.account_id is None:
        raise AuthenticationError
    snapshot = await accounts.editor_snapshot(caller.account_id)
    page = sort.page(
        snapshot.account.identities,
        selector=resolve_selector(offset=offset, cursor=cursor),
        page_size=page_size,
        identifier=lambda row: row.id,
        created_at=lambda row: row.created_at,
    )
    return Response(
        Page[IdentityDetail].from_domain(page, lambda identity: IdentityDetail.from_domain(identity, snapshot.account)),
        headers={"ETag": revision_etag(Revision(EditTarget.account(caller.account_id), snapshot.account.revision))},
    )


@put(
    "/me/identities/{identity_id:int}/visibility",
    responses=responses(401, 403, 404, 412, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="account_identity_visibility_set",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={
        "_reservation": Provide(reserve_edit_request),
        "operation_id": Provide(edit_operation_id, sync_to_thread=False),
    },
)
async def set_identity_visibility(
    identity_id: FromPath[int],
    data: JSONBody[IdentityVisibilityRequest],
    accounts: Accounts,
    caller: ManageCaller,
    application: Application,
    operation_id: NamedDependency[SkipValidation[UUID]],
    if_match: IfMatch = None,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[IdentityDetail]:
    """Publish or withhold one linked identity on the public creator profile."""
    response_headers: dict[str, str] = {}
    if caller.account_id is None:
        raise AuthenticationError
    await application.edits.execute(
        EditCommand(
            VISIBILITY_EDIT,
            (expected_revision(EditTarget.account(caller.account_id), if_match),),
            EditValues.of({"identity_id": identity_id, "is_public": data.public}),
            operation_id=operation_id,
        )
    )
    snapshot = await accounts.editor_snapshot(caller.account_id)
    response_headers["ETag"] = revision_etag(Revision(EditTarget.account(caller.account_id), snapshot.account.revision))
    identity = next((identity for identity in snapshot.account.identities if identity.id == identity_id), None)
    if identity is None:
        raise AccountIdentityNotFoundError(identity_id, account_id=caller.account_id)
    return Response(
        content=IdentityDetail.from_domain(identity, snapshot.account), headers=response_headers, status_code=200
    )


@delete(
    "/me/identities/{identity_id:int}",
    status_code=204,
    responses=responses(401, 403, 404, 409, 412, 422, 503),
    response_headers=[EDIT_ETAG],
    operation_id="account_identity_unlink",
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=cli_command("account.identity.unlink", interaction="direct")),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={
        "_reservation": Provide(reserve_edit_request),
        "operation_id": Provide(edit_operation_id, sync_to_thread=False),
    },
)
async def unlink_identity(
    identity_id: FromPath[int],
    caller: ManageCaller,
    application: Application,
    operation_id: NamedDependency[SkipValidation[UUID]],
    if_match: IfMatch = None,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[None]:
    """Unlink one identity from the caller's account.

    Removing the last identity the account can sign in with returns 409 `LAST_IDENTITY`;
    `can_unlink` on each listed identity says so in advance.
    Existing creator credits remain attached to the account.
    """
    if caller.account_id is None:
        raise AuthenticationError
    expected = expected_revision(EditTarget.account(caller.account_id), if_match)
    result = await application.edits.execute(
        EditCommand(UNLINK_EDIT, (expected,), EditValues.of({"identity_id": identity_id}), operation_id=operation_id)
    )
    return Response(content=None, status_code=204, headers={"ETag": revision_etag(result.outcome.revisions[0])})


@post(
    "/me/minecraft-link/preview",
    responses=responses(400, 401, 403, 404, 409, 422, 429, 503),
    operation_id="account_minecraft_link_preview",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def preview_minecraft_link(
    data: JSONBody[MinecraftLinkCodeRequest],
    accounts: Accounts,
    caller: ManageCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> MinecraftLinkPreview:
    """Hold an in-game `/link` code and show the Java player it would link.

    Wrong codes count toward a lockout (429). A player that conflicts with the caller's
    Java identities, or that another account holds, returns 409 `ACCOUNT_ALREADY_LINKED`.
    """
    caller.browser_binding()
    return MinecraftLinkPreview.from_domain(await accounts.reserve_minecraft_link(data.code))


@post(
    "/me/minecraft-link",
    responses=responses(400, 401, 403, 404, 409, 422, 429, 503),
    operation_id="account_minecraft_link",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def link_minecraft(
    data: JSONBody[MinecraftLinkRequest],
    accounts: Accounts,
    caller: ManageCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> MinecraftIdentityRefresh:
    """Link the previewed Java player after the user accepts the privacy notice.

    `privacy_notice_version` must be the version `GET /privacy/policy` returns now, or 409
    `CONSENT_VERSION_STALE` asks the page to show the new notice. A lapsed hold returns 422
    `LINK_RESERVATION_EXPIRED`; preview the code again.
    """
    caller.browser_binding()
    refresh = await accounts.link_minecraft_account(
        data.code,
        consent=PrivacyNoticeReceipt(version=data.privacy_notice_version, granted_at=Instant.now()),
        reservation_token=data.reservation_token,
    )
    return MinecraftIdentityRefresh.from_domain(refresh)


@post(
    "/me/merge-code",
    responses=responses(401, 403, 404, 503),
    operation_id="account_merge_code_create",
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=cli_command("account.merge.code", interaction="direct")),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def create_merge_code(
    accounts: Accounts, caller: ManageCaller, *, _reservation: NamedDependency[SkipValidation[None]]
) -> MergeCodeDetail:
    """Create a code allowing another account to absorb this account.

    Create the code while signed in to the account being given up, then redeem it
    as the account being kept. Completing the merge permanently redirects the old
    account ID. The code is shown on creation and replaces any previous code.
    """
    if caller.account_id is None:
        raise AuthenticationError
    code, ticket = await accounts.create_merge_code()
    return MergeCodeDetail(code=code, expires_at=ticket.expires_at)


@post(
    "/me/merge/preview",
    responses=responses(400, 401, 403, 404, 422, 503),
    operation_id="account_merge_preview",
    return_dto=MergePreviewDTO,
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=cli_command("account.merge.preview", interaction="direct")),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def preview_merge(
    data: JSONBody[MergeRequest],
    accounts: Accounts,
    caller: ManageCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> MergePreview:
    """Describe what redeeming a merge code would move, without spending it.

    A merge cannot be undone, so this exists to be shown before the irreversible call.
    """
    if caller.account_id is None:
        raise AuthenticationError
    return await accounts.preview_merge(data.code)


@post(
    "/me/merge",
    responses=responses(400, 401, 403, 404, 422, 503),
    operation_id="account_merge_complete",
    return_dto=AccountMergeDTO,
    security=[WEB_WRITE, DEVICE],
    opt=contract(cli=cli_command("account.merge.complete", interaction="direct")),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def complete_merge(
    data: JSONBody[MergeRequest],
    accounts: Accounts,
    caller: ManageCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> AccountMerge:
    """Absorb the account that minted this code into the caller's account.

    Irreversible: the absorbed account's ID becomes a permanent redirect to the caller's.
    """
    if caller.account_id is None:
        raise AuthenticationError
    return await accounts.complete_merge(data.code)


@get(
    "/me/merge-offers/{absorbed_account_id:uuid}",
    responses=responses(401, 403, 404, 422, 503),
    operation_id="account_merge_offer_preview",
    return_dto=MergePreviewDTO,
    security=[WEB],
    opt=contract(cli=browser_only()),
    guards=[requires(ACCOUNT_SELF_MANAGE)],
)
async def preview_merge_offer(
    absorbed_account_id: FromPath[UUID], accounts: Accounts, caller: ManageCaller
) -> MergePreview:
    """Describe the account a link conflict offered to merge into the caller's.

    The offer lasts ten minutes from the link, and only the account that linked may see or
    complete it.
    """
    caller.browser_binding()
    return await accounts.preview_merge_offer(absorbed_account_id)


@post(
    "/me/merge-offers/{absorbed_account_id:uuid}",
    responses=responses(401, 403, 404, 422, 503),
    operation_id="account_merge_offer_complete",
    return_dto=AccountMergeDTO,
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_MANAGE)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def complete_merge_offer(
    absorbed_account_id: FromPath[UUID],
    accounts: Accounts,
    caller: ManageCaller,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> AccountMerge:
    """Absorb the offered account into the caller's. Irreversible.

    Requires a browser sign-in from the last ten minutes (`signed_in_at` on `/session`);
    otherwise 403 `RECENT_SIGN_IN_REQUIRED` asks the user to sign in again.
    """
    return await accounts.complete_merge_offer(absorbed_account_id, caller.recent_account_proof())


@get(
    "/{account_id:uuid}",
    responses=responses(404, 422, 503),
    operation_id="account_public_get",
    return_dto=PublicAccountDTO,
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_public_account(
    account_id: FromPath[UUID], accounts: Accounts, application: Application, caller: CurrentCaller
) -> PublicCreatorProfile:
    """Return an account's public profile, following account-merge redirects.

    The account service applies profile and identity visibility before this route
    serializes the result. Your own ID returns the same public view; `/accounts/me` is the private one.
    """
    profile = await accounts.get_public_profile(account_id)
    if profile is None:
        raise AccountNotFoundError(public_id=account_id)
    return await BrowserViews(application, caller).creator(profile)


@get(
    "/{account_id:uuid}/collections",
    operation_id="account_public_collections",
    security=[ANONYMOUS, WEB, DEVICE],
    opt=contract(cli=transport_only()),
    responses=responses(400, 422, 503),
    response_class=ListResponse,
)
async def public_collections(
    account_id: FromPath[UUID],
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
        await application.collections.list_public(account_id, selector, page_size, include_private=include_private)
    )


@post(
    "/{account_id:str}/minecraft/refresh",
    responses=responses(400, 401, 403, 404, 409, 503),
    operation_id="account_minecraft_refresh",
    security=[ANONYMOUS],
    opt=contract(cli=cli_command("account.refresh", interaction="direct")),
    status_code=200,
    guards=[requires(ACCOUNT_IDENTITY_REFRESH)],
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
)
async def refresh_minecraft_identity(
    caller: NamedDependency[SkipValidation[Caller]],
    target: TargetAccount,
    accounts: Accounts,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> MinecraftIdentityRefresh:
    """Re-read an account's linked Minecraft name. Credits on builds keep the name they were published with.

    Another account's name needs `account.identity.refresh_any`. Rate limited and
    idempotency-gated because it reaches Mojang on every call.
    """
    return MinecraftIdentityRefresh.from_domain(await accounts.refresh_java_identity(target))


@get(
    "/{account_id:str}/profile",
    responses=responses(400, 401, 403, 404, 503),
    response_headers=[EDIT_ETAG],
    operation_id="account_profile_get",
    security=[WEB],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_SELF_READ)],
)
async def get_profile(
    target: TargetAccount, accounts: Accounts, caller: NamedDependency[SkipValidation[Caller]]
) -> Response[ProfileEditorDetail]:
    """Read a profile and its revision, hidden fields included.

    Another account's profile needs `account.profile.moderate`.
    """
    response_headers: dict[str, str] = {}
    snapshot = await accounts.editor_snapshot(target)
    response_headers["ETag"] = revision_etag(Revision(EditTarget.account(target), snapshot.account.revision))
    return Response(
        content=ProfileEditorDetail.from_snapshot(snapshot),
        headers=response_headers,
        status_code=200,
    )


@delete(
    "/{account_id:str}/profile",
    responses=responses(400, 401, 403, 404, 412, 422, 428, 503),
    response_headers=[EDIT_ETAG],
    operation_id="account_profile_clear",
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    status_code=200,
    guards=[requires(ACCOUNT_PROFILE_MODERATE)],
    dependencies={
        "_reservation": Provide(reserve_edit_request),
        "operation_id": Provide(edit_operation_id, sync_to_thread=False),
    },
)
async def clear_profile(
    target: TargetAccount,
    accounts: Accounts,
    caller: NamedDependency[SkipValidation[Caller]],
    application: Application,
    operation_id: NamedDependency[SkipValidation[UUID]],
    if_match: RequiredIfMatch = None,
    *,
    _reservation: NamedDependency[SkipValidation[None]],
) -> Response[ProfileEditorDetail]:
    """Clear profile content at the revision staff reviewed, retaining moderation attribution."""
    response_headers: dict[str, str] = {}
    if if_match is None:
        raise RevisionRequiredError
    await application.edits.execute(
        EditCommand(
            PROFILE_CLEAR,
            (expected_revision(EditTarget.account(target), if_match),),
            EditValues.of({}),
            operation_id=operation_id,
        )
    )
    snapshot = await accounts.editor_snapshot(target)
    response_headers["ETag"] = revision_etag(Revision(EditTarget.account(target), snapshot.account.revision))
    return Response(
        content=ProfileEditorDetail.from_snapshot(snapshot),
        headers=response_headers,
        status_code=200,
    )


@get(
    "/{account_id:uuid}/creator-stats",
    operation_id="account_creator_stats",
    responses=responses(404, 503),
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
    dependencies={"statistics": Provide(get_catalogue_stats, sync_to_thread=False)},
)
async def account_creator_stats(
    account_id: FromPath[UUID], accounts: Accounts, statistics: CatalogueStatistics, caller: CurrentCaller
) -> CreatorStats:
    """Summarize the builds publicly attributed to an account, following merge redirects."""
    await accounts.resolve_public_id(account_id)
    return await statistics.creator_stats(BuildListFilters(public_account_ids=(account_id,)))


@get(
    "/me/credited-names",
    operation_id="account_credited_names",
    security=[WEB, DEVICE],
    guards=[requires(ACCOUNT_SELF_READ)],
    opt=contract(cli=transport_only()),
)
async def credited_names(accounts: Accounts, caller: CurrentCaller) -> list[CreditedNameCount]:
    """Return names currently credited to this account on published builds."""
    return list(await accounts.credited_names())


@get(
    "/me/claims",
    operation_id="account_credit_claims",
    security=[WEB, DEVICE],
    guards=[requires(ACCOUNT_SELF_READ)],
    responses=responses(400, 401, 403, 422, 503),
    opt=contract(cli=transport_only()),
)
async def own_credit_claims(
    accounts: Accounts,
    caller: CurrentCaller,
    history: FromQuery[bool] = False,
    claim_id: FromQuery[int | None] = None,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
) -> Page[CreditClaimDetail]:
    """Return pending claims, or resolved claims when history is requested."""
    page = await accounts.credit_claim_page(
        history=history,
        claim_id=claim_id,
        selector=resolve_selector(offset=offset, cursor=cursor, sort=sort),
        page_size=page_size,
    )
    return Page.from_domain(page, CreditClaimDetail.from_claim)


@get(
    "/me/builds",
    operation_id="account_builds",
    security=[WEB],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 422, 503),
    response_headers={"Cache-Control": "private, no-store"},
)
async def credited_builds(
    application: Application,
    caller: CurrentCaller,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
) -> Page[PortfolioBuild]:
    """List published builds this account submitted or is credited on, including private attributions.

    `roles` is empty for a build the account submitted without a credit.
    """
    if caller.kind != "account":
        raise AuthenticationError
    return Page.from_domain(
        await application.viewer_queries.portfolio(resolve_selector(offset=offset, cursor=cursor, sort=sort), page_size)
    )


@put(
    "/me/favourites/{build_id:int}",
    operation_id="account_save_favourite",
    status_code=204,
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 404, 422, 503),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    guards=[requires(ACCOUNT_SELF_MANAGE)],
)
async def save_favourite(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    build_id: Annotated[int, PathParameter(ge=1, le=2**63 - 1)],
) -> None:
    """Save a published build to the caller's favourites."""
    await application.favourites.save(build_id)


@delete(
    "/me/favourites/{build_id:int}",
    operation_id="account_remove_favourite",
    status_code=204,
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 422, 503),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    guards=[requires(ACCOUNT_SELF_MANAGE)],
)
async def remove_favourite(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    build_id: Annotated[int, PathParameter(ge=1, le=2**63 - 1)],
) -> None:
    """Remove a build from the caller's favourites."""
    await application.favourites.remove(build_id)


@get(
    "/me/favourites",
    operation_id="account_list_favourites",
    status_code=200,
    security=[WEB],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 422, 503),
    guards=[requires(ACCOUNT_SELF_READ)],
)
async def list_favourites(
    application: Application, caller: CurrentCaller, cursor: CursorParam = None, page_size: PageSizeParam = 20
) -> Page[PublicBuildSummary]:
    """List the caller's visible favourites, newest save first."""
    return Page.from_domain(await application.favourites.page(resolve_selector(offset=None, cursor=cursor), page_size))


@get(
    "/me/favourites/matching",
    operation_id="account_matching_favourites",
    status_code=200,
    security=[WEB],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 422, 503),
    guards=[requires(ACCOUNT_SELF_READ)],
)
async def matching_favourites(
    application: Application,
    caller: CurrentCaller,
    build_ids: Annotated[list[Annotated[int, Meta(ge=1, le=2**63 - 1)]], QueryParameter(min_items=1, max_items=100)],
) -> tuple[int, ...]:
    """Return the visible builds in this batch that the caller has saved."""
    return await application.favourites.matching(build_ids)


@get(
    "/me/saved-filters",
    operation_id="account_list_saved_filters",
    status_code=200,
    security=[WEB],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 503),
    guards=[requires(ACCOUNT_SELF_READ)],
)
async def list_saved_filters(application: Application, caller: CurrentCaller) -> tuple[SavedFilterDetail, ...]:
    """List the caller's saved filters for the builds and records listings, by name."""
    return await application.saved_filters.list()


@post(
    "/me/saved-filters",
    operation_id="account_save_filter",
    status_code=201,
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 409, 422, 503),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    guards=[requires(ACCOUNT_SELF_MANAGE)],
)
async def save_filter(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    data: JSONBody[SavedFilterCreate],
) -> SavedFilterDetail:
    """Save a filter, replacing the listing's filter of the same name. A new default replaces the old one."""
    return await application.saved_filters.save(data)


@put(
    "/me/saved-filters/{filter_id:uuid}",
    operation_id="account_update_saved_filter",
    status_code=200,
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 404, 409, 422, 503),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    guards=[requires(ACCOUNT_SELF_MANAGE)],
)
async def update_saved_filter(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    filter_id: FromPath[UUID],
    data: JSONBody[SavedFilterUpdate],
) -> SavedFilterDetail:
    """Rename a saved filter and choose whether it opens its listing."""
    return await application.saved_filters.update(filter_id, data)


@delete(
    "/me/saved-filters/{filter_id:uuid}",
    operation_id="account_remove_saved_filter",
    status_code=204,
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
    responses=responses(401, 403, 422, 503),
    dependencies={"_reservation": Provide(reserve_idempotent_request)},
    guards=[requires(ACCOUNT_SELF_MANAGE)],
)
async def remove_saved_filter(
    application: Application,
    caller: CurrentCaller,
    _reservation: NamedDependency[SkipValidation[None]],
    filter_id: FromPath[UUID],
) -> None:
    """Delete a saved filter."""
    await application.saved_filters.remove(filter_id)


router = Router(
    opt={"x-squid-private-response": True},
    dependencies={
        "accounts": Provide(get_accounts, sync_to_thread=False),
        "target": Provide(resolve_account),
    },
    path="/accounts",
    tags=["accounts"],
    route_handlers=[
        save_favourite,
        remove_favourite,
        list_favourites,
        matching_favourites,
        list_saved_filters,
        save_filter,
        update_saved_filter,
        remove_saved_filter,
        credited_builds,
        public_collections,
        get_me,
        delete_me,
        export_me,
        credited_names,
        own_credit_claims,
        account_creator_stats,
        set_build_indexing,
        update_profile,
        list_identities,
        set_identity_visibility,
        unlink_identity,
        preview_minecraft_link,
        link_minecraft,
        create_merge_code,
        preview_merge,
        complete_merge,
        preview_merge_offer,
        complete_merge_offer,
        get_public_account,
        refresh_minecraft_identity,
        get_profile,
        clear_profile,
    ],
)
