"""Profile, visibility, and identity-management route contracts."""

from collections.abc import Iterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast, override
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from whenever import Instant

from squid.api.revisions import RevisionRequiredError
from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.accounts import (
    clear_profile,
    complete_merge,
    create_merge_code,
    link_minecraft,
    list_identities,
    preview_merge,
    preview_minecraft_link,
    set_identity_visibility,
    unlink_identity,
    update_profile,
)
from squid.api.v1.schemas.accounts import (
    IdentityVisibilityRequest,
    MergeRequest,
    MinecraftLinkCodeRequest,
    MinecraftLinkRequest,
    ProfileUpdateRequest,
)
from squid.core.accounts.application import AccountService
from squid.core.accounts.application.edits import AccountEditorSnapshot
from squid.core.accounts.domain import (
    AccountMerge,
    IdentityProvider,
    IdentityRefresh,
    LinkPreview,
    LinkReservation,
    MergePreview,
    PrivacyNoticeReceipt,
    ProfileLink,
    ProfileUpdate,
)
from squid.core.accounts.errors import InvalidMergeCodeError, LastIdentityError
from squid.core.accounts.models import Account, AccountIdentity, AccountProfile, MergeTicket
from squid.core.actors import current_acting_context
from squid.core.errors import AuthenticationError, AuthorizationError
from squid.core.sentinel import UNSET
from tests.support.account_edits import AccountEditRecorder
from tests.support.acting import ActorBound

JAVA_UUID = UUID("11111111-1111-1111-1111-111111111111")
SURVIVING_ID = UUID("22222222-2222-4222-8222-222222222222")
ABSORBED_ID = UUID("33333333-3333-4333-8333-333333333333")
DISCORD = replace(AccountIdentity.discord(7), id=1)
JAVA = replace(AccountIdentity.java(JAVA_UUID, username="Steve"), id=2)


def _caller() -> Caller:
    return Caller(kind="account", subject="account:1", nodes=UNBOUNDED, account_id=1)


@pytest.fixture(autouse=True)
def _signed_in() -> Iterator[None]:
    """Bind the caller that authentication would, since tests call the handlers directly."""
    with current_acting_context.set(_caller().context()):
        yield


class AccountRecorder(ActorBound, AccountService):
    def __init__(
        self,
        *,
        identities: tuple[AccountIdentity, ...] = (DISCORD, JAVA),
        profile: AccountProfile | None = None,
        unlink_error: Exception | None = None,
        merge_error: Exception | None = None,
    ) -> None:
        self.identities = identities
        self.profile = profile or AccountProfile.empty(1)
        self.unlink_error = unlink_error
        self.merge_error = merge_error
        self.profile_updates: list[tuple[int, ProfileUpdate]] = []
        self.visibility_updates: list[tuple[int, int, bool]] = []
        self.unlinks: list[tuple[int, int]] = []
        self.clears: list[int] = []
        self.merge_codes: list[int] = []
        self.merge_previews: list[tuple[int, str]] = []
        self.merges: list[tuple[int, str]] = []

    @override
    async def editor_snapshot(self, account_id: int) -> AccountEditorSnapshot:
        return AccountEditorSnapshot(Account(id=account_id, identities=self.identities), self.profile)

    @override
    async def list_identities(self) -> tuple[AccountIdentity, ...]:
        return self.identities

    async def upsert_profile(self, account_id: int, update_request: ProfileUpdate) -> AccountProfile:
        self.profile_updates.append((account_id, update_request))
        return self.profile

    async def set_identity_visibility(self, account_id: int, identity_id: int, *, is_public: bool) -> AccountIdentity:
        self.visibility_updates.append((account_id, identity_id, is_public))
        self.identities = tuple(
            replace(row, is_public=is_public) if row.id == identity_id else row for row in self.identities
        )
        return replace(JAVA, is_public=is_public)

    async def unlink_identity(self, account_id: int, identity_id: int) -> AccountIdentity:
        self.unlinks.append((account_id, identity_id))
        if self.unlink_error is not None:
            raise self.unlink_error
        return JAVA

    @override
    async def create_merge_code(self) -> tuple[str, MergeTicket]:
        actor = self.acting_actor()
        account_id = actor.require_account_id()
        self.merge_codes.append(account_id)
        return "ABCD2345", MergeTicket(
            account_id=1, created_at=Instant.from_utc(2026, 8, 18), expires_at=Instant.from_utc(2026, 8, 18, 0, 10)
        )

    @override
    async def preview_merge(self, code: str) -> MergePreview:
        actor = self.acting_actor()
        surviving_account_id = actor.require_account_id()
        self.merge_previews.append((surviving_account_id, code))
        return MergePreview(
            absorbed_public_account_id=ABSORBED_ID,
            alias_names=("Notch",),
            identity_count=2,
            build_count=3,
        )

    @override
    async def complete_merge(self, code: str, *, now: Instant | None = None) -> AccountMerge:
        actor = self.acting_actor()
        surviving_account_id = actor.require_account_id()
        self.merges.append((surviving_account_id, code))
        if self.merge_error is not None:
            raise self.merge_error
        return AccountMerge(1, 2, SURVIVING_ID, ABSORBED_ID)


def _accounts(
    *,
    identities: tuple[AccountIdentity, ...] = (DISCORD, JAVA),
    profile: AccountProfile | None = None,
    unlink_error: Exception | None = None,
) -> AccountRecorder:
    return AccountRecorder(identities=identities, profile=profile, unlink_error=unlink_error)


async def _update_profile(body: ProfileUpdateRequest, accounts: AccountRecorder, caller: Caller):
    return await update_profile.fn(
        body,
        accounts,
        caller,
        cast(Any, SimpleNamespace(edits=AccountEditRecorder(accounts))),
        uuid4(),
        '"account-1-r1"',
        _reservation=None,
    )


async def _set_identity_visibility(
    identity_id: int, body: IdentityVisibilityRequest, accounts: AccountRecorder, caller: Caller
):
    return await set_identity_visibility.fn(
        identity_id,
        body,
        accounts,
        caller,
        cast(Any, SimpleNamespace(edits=AccountEditRecorder(accounts))),
        uuid4(),
        '"account-1-r1"',
        _reservation=None,
    )


async def _unlink_identity(identity_id: int, accounts: AccountRecorder, caller: Caller):
    return await unlink_identity.fn(
        identity_id,
        caller,
        cast(Any, SimpleNamespace(edits=AccountEditRecorder(accounts))),
        uuid4(),
        '"account-1-r1"',
        _reservation=None,
    )


class TestProfileUpdate:
    async def test_omitted_fields_are_left_alone_and_null_clears(self) -> None:
        accounts = _accounts()
        body = ProfileUpdateRequest.model_validate({"bio": None, "display_name": "Steve"})

        await _update_profile(body, accounts, _caller())

        update = accounts.profile_updates[0][1]
        assert update.display_name == "Steve"
        assert update.bio is None
        # Never sent, so it must not reach the service as a clear.
        assert update.pronouns is UNSET

    async def test_links_reach_the_service_as_domain_values(self) -> None:
        accounts = _accounts()
        body = ProfileUpdateRequest.model_validate({"links": [{"label": "Site", "url": "https://example.com"}]})

        await _update_profile(body, accounts, _caller())

        assert accounts.profile_updates[0][1].links == (ProfileLink("Site", "https://example.com"),)

    async def test_hidden_null_is_treated_as_false_rather_than_a_clear(self) -> None:
        accounts = _accounts()

        await _update_profile(ProfileUpdateRequest.model_validate({"hidden": None}), accounts, _caller())

        assert accounts.profile_updates[0][1].hidden is False

    async def test_the_response_renders_the_saved_profile(self) -> None:
        profile = AccountProfile(account_id=1, display_name="Steve", avatar_identity_id=2)
        accounts = _accounts(profile=profile)

        response = await _update_profile(ProfileUpdateRequest(), accounts, _caller())

        assert response.headers["ETag"] == f'"account-1-r{response.content.revision}"'
        assert response.content.display_name == "Steve"
        assert response.content.avatar is not None
        assert response.content.avatar.provider is IdentityProvider.JAVA

    async def test_an_unauthenticated_caller_is_rejected(self) -> None:
        anonymous = Caller(kind="anonymous", subject="anonymous")

        with pytest.raises(AuthenticationError):
            await _update_profile(ProfileUpdateRequest(), _accounts(), anonymous)

    async def test_unknown_fields_are_refused(self) -> None:
        with pytest.raises(ValueError, match=r"extra_forbidden|Extra inputs"):
            ProfileUpdateRequest.model_validate({"nickname": "Steve"})


class TestIdentities:
    async def test_listing_includes_hidden_identities(self) -> None:
        accounts = _accounts(identities=(DISCORD, replace(JAVA, is_public=False)))

        response = await list_identities.fn(accounts, _caller())

        assert response.headers["ETag"] == '"account-1-r1"'
        assert [identity.id for identity in response.content.items] == [1, 2]
        assert [identity.is_public for identity in response.content.items] == [True, False]

    async def test_visibility_is_set_on_the_callers_own_account(self) -> None:
        accounts = _accounts()

        response = await _set_identity_visibility(2, IdentityVisibilityRequest(public=False), accounts, _caller())

        assert accounts.visibility_updates == [(1, 2, False)]
        assert response.content.is_public is False

    async def test_unlink_returns_the_resulting_account_revision(self) -> None:
        accounts = _accounts()

        response = await _unlink_identity(2, accounts, _caller())

        assert accounts.unlinks == [(1, 2)]
        assert response.status_code == 204
        assert response.headers["ETag"] == '"account-1-r2"'

    async def test_unlinking_the_last_identity_surfaces_a_conflict(self) -> None:
        accounts = _accounts(unlink_error=LastIdentityError(account_id=1))

        with pytest.raises(LastIdentityError):
            await _unlink_identity(1, accounts, _caller())


class TestStaffClear:
    async def test_clearing_targets_the_named_account_and_displayed_revision(self) -> None:
        accounts = _accounts()
        edits = AsyncMock()
        await clear_profile.fn(
            42,
            accounts,
            _caller(),
            cast(Any, SimpleNamespace(edits=edits)),
            uuid4(),
            '"account-42-r7"',
            _reservation=None,
        )
        (command,) = edits.execute.call_args.args
        assert command.kind == "accounts.profile_clear"
        assert command.expected[0].target.key == "42"
        assert command.expected[0].value == 7

    async def test_clearing_requires_the_displayed_revision(self) -> None:
        edits = AsyncMock()
        with pytest.raises(RevisionRequiredError):
            await clear_profile.fn(
                42, _accounts(), _caller(), cast(Any, SimpleNamespace(edits=edits)), uuid4(), _reservation=None
            )
        edits.execute.assert_not_called()


class TestMerge:
    def _merge_accounts(self, *, merge_error: Exception | None = None) -> AccountRecorder:
        return AccountRecorder(merge_error=merge_error)

    async def test_a_code_is_minted_for_the_calling_account(self) -> None:
        """The account being absorbed issues the code that authorizes the merge."""
        accounts = self._merge_accounts()

        response = await create_merge_code.fn(accounts, _caller(), _reservation=None)

        assert accounts.merge_codes == [1]
        assert response.code == "ABCD2345"

    async def test_the_preview_names_what_would_move(self) -> None:
        accounts = self._merge_accounts()

        response = await preview_merge.fn(MergeRequest(code="ABCD2345"), accounts, _caller(), _reservation=None)

        assert response.absorbed_public_account_id == ABSORBED_ID
        assert response.alias_names == ("Notch",)
        assert response.build_count == 3

    async def test_completing_reports_the_permanent_redirect(self) -> None:
        accounts = self._merge_accounts()

        response = await complete_merge.fn(MergeRequest(code="ABCD2345"), accounts, _caller(), _reservation=None)

        assert accounts.merges == [(1, "ABCD2345")]
        assert response.surviving_public_account_id == SURVIVING_ID
        assert response.redirected_public_account_id == ABSORBED_ID

    async def test_a_bad_code_surfaces_as_a_validation_error(self) -> None:
        accounts = self._merge_accounts(merge_error=InvalidMergeCodeError())

        with pytest.raises(InvalidMergeCodeError):
            await complete_merge.fn(MergeRequest(code="NOPE"), accounts, _caller(), _reservation=None)

    async def test_an_unauthenticated_caller_cannot_mint(self) -> None:
        anonymous = Caller(kind="anonymous", subject="anonymous")

        with pytest.raises(AuthenticationError):
            await create_merge_code.fn(self._merge_accounts(), anonymous, _reservation=None)


@pytest.mark.parametrize("kind", ["profile", "visibility", "unlink"])
async def test_account_writes_accept_latest_state(kind: str) -> None:
    accounts = _accounts()
    recorder = AccountEditRecorder(accounts)
    services = cast(Any, SimpleNamespace(edits=recorder))
    if kind == "profile":
        operation = update_profile.fn(
            ProfileUpdateRequest(bio="new"), accounts, _caller(), services, uuid4(), None, _reservation=None
        )
    elif kind == "visibility":
        operation = set_identity_visibility.fn(
            2, IdentityVisibilityRequest(public=False), accounts, _caller(), services, uuid4(), None, _reservation=None
        )
    else:
        operation = unlink_identity.fn(2, _caller(), services, uuid4(), None, _reservation=None)
    await operation
    assert recorder.commands[0].expected[0].value is None


class MinecraftLinkRecorder(ActorBound, AccountService):
    def __init__(self) -> None:
        self.links: list[tuple[str, PrivacyNoticeReceipt, str | None]] = []

    @override
    async def reserve_minecraft_link(self, code: str, *, ttl_seconds: int = 180) -> LinkReservation:
        return LinkReservation("held", Instant.from_utc(2026, 8, 1), LinkPreview(JAVA_UUID, "Steve"))

    @override
    async def link_minecraft_account(
        self, code: str, *, consent: PrivacyNoticeReceipt, reservation_token: str | None = None
    ) -> IdentityRefresh:
        actor = self.acting_actor()
        self.links.append((code, consent, reservation_token))
        return IdentityRefresh(actor.require_account_id(), JAVA_UUID, "Steve")


class TestMinecraftLink:
    async def test_preview_holds_the_code_and_linking_passes_consent_through(self) -> None:
        accounts = MinecraftLinkRecorder()
        browser = replace(_caller(), browser_session_id="session")

        preview = await preview_minecraft_link.fn(
            MinecraftLinkCodeRequest(code="1234567890"), accounts, browser, _reservation=None
        )
        linked = await link_minecraft.fn(
            MinecraftLinkRequest(
                code="1234567890", reservation_token=preview.reservation_token, privacy_notice_version="v1"
            ),
            accounts,
            browser,
            _reservation=None,
        )

        assert (preview.minecraft_uuid, preview.ign, preview.reservation_token) == (JAVA_UUID, "Steve", "held")
        ((code, consent, token),) = accounts.links
        assert (code, consent.version, token) == ("1234567890", "v1", "held")
        assert linked.ign == "Steve"

    async def test_only_a_browser_session_can_consent(self) -> None:
        with pytest.raises(AuthorizationError):
            await preview_minecraft_link.fn(
                MinecraftLinkCodeRequest(code="1234567890"), MinecraftLinkRecorder(), _caller(), _reservation=None
            )
