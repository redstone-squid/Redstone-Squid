"""What `/account` answers with, and to whom."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any, cast, override
from uuid import UUID

import discord
from whenever import Instant

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.creator_page import CreatorPage
from squid.bot.accounts.overview import AccountOverview, LinkConfirmationAnswer
from squid.bot.accounts.profile_editor import ProfileEditor
from squid.bot.accounts.workspace import AccountWorkspace
from squid.bot.utils.permissions import Grants
from squid.core.accounts.domain import (
    AccountMerge,
    CreditedAlias,
    IdentityProvider,
    IdentityRefresh,
    LinkPreview,
    LinkReservation,
    MergePreview,
    PrivacyNoticeReceipt,
    PublicCreatorProfile,
)
from squid.core.accounts.models import Account, AccountIdentity, AccountProfile
from squid.core.actors import Actor, UserActor
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import ACCOUNT_IDENTITY_REFRESH_ANY
from squid_reactivity import transaction
from squid_ui.content.text import source_text
from squid_ui.ext.discord import Everyone, MessageRoot, SubmitEvent
from squid_ui.ext.discord.testing import commit_render, interaction_harness
from squid_ui.interactions import Visibility
from squid_ui.testing import RecordingResponder, keys, submit_event
from tests.support.account_edits import AccountEditRecorder
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.discord import FakeClient
from tests.support.services import bot_application

ACCOUNT_ID = 42
AUTHOR_ID = 555
NOW = Instant.from_utc(2026, 8, 19)
CONSENTED = PrivacyNoticeReceipt.grant_current()
JAVA_UUID = UUID("11111111-1111-1111-1111-111111111111")

DISCORD = replace(AccountIdentity.discord(AUTHOR_ID), id=1, verified_at=NOW)
JAVA = replace(AccountIdentity.java(JAVA_UUID, username="Notch"), id=2, verified_at=NOW)


async def edit_actor() -> Actor:
    return UserActor(account_id=ACCOUNT_ID, discord_user_id=AUTHOR_ID)


def _seeded(*identities: AccountIdentity, consent: PrivacyNoticeReceipt | None = CONSENTED) -> InMemoryAccountService:
    """The real account service holding the author's account, ACCOUNT_ID."""
    accounts = InMemoryAccountService()
    accounts.repository.accounts[ACCOUNT_ID] = Account(
        identities=identities, consent=consent, id=ACCOUNT_ID, created_at=NOW, public_account_id=UUID(int=ACCOUNT_ID)
    )
    return accounts


def stored(panel: AccountOverview) -> FakeAccountRepository:
    return cast(InMemoryAccountService, panel.edits._client.current_application().accounts).repository


def _workspace(*, accounts: InMemoryAccountService, **kwargs: Any) -> AccountWorkspace:
    application = bot_application(
        accounts=accounts,
        edits=AccountEditRecorder(accounts.repository),
    )
    return AccountWorkspace(
        client=FakeClient.serving(application),
        actor=edit_actor,
        **kwargs,
    )


def _overview(*, accounts: InMemoryAccountService, **kwargs: Any) -> AccountOverview:
    application = bot_application(accounts=accounts, edits=AccountEditRecorder(accounts.repository))
    return AccountOverview(client=FakeClient.serving(application), actor=edit_actor, **kwargs)


async def no_consent_request(
    event: ui.ActionEvent,
    answered: LinkConfirmationAnswer,
    *,
    preview: LinkPreview,
    on_abandon: Callable[[], Awaitable[None]] | None = None,
    timeout: float = 120.0,
) -> bool:
    del event, answered, preview, on_abandon, timeout
    return False


class ConsentCapture:
    """Keep the continuation so tests can accept, cancel, or abandon the notice after opening."""

    def __init__(self, *, opened: bool = True) -> None:
        self.opened = opened
        self.answered: LinkConfirmationAnswer | None = None
        self.preview: LinkPreview | None = None
        self.on_abandon: Callable[[], Awaitable[None]] | None = None
        self.timeout: float | None = None

    async def __call__(
        self,
        event: ui.ActionEvent,
        answered: LinkConfirmationAnswer,
        *,
        preview: LinkPreview,
        on_abandon: Callable[[], Awaitable[None]] | None = None,
        timeout: float = 120.0,
    ) -> bool:
        del event
        self.answered = answered
        self.preview = preview
        self.on_abandon = on_abandon
        self.timeout = timeout
        return self.opened


async def no_refresh(*, changed_account_id: int | None = None) -> None:
    pass


@dataclass
class TextResponder(RecordingResponder):
    """Keeps each notice as given, so tests can compare message objects."""

    texts: list[ui.TextLike] = field(default_factory=list)

    @override
    async def notice(self, text: ui.TextLike, *, visibility: Visibility = Visibility.PRIVATE) -> None:
        self.texts.append(text)
        await super().notice(text, visibility=visibility)


def notice_source(**values: object) -> SubmitEvent:
    return cast(SubmitEvent, submit_event(values, responder=TextResponder()))


def notices(event: ui.ActionEventView) -> list[ui.TextLike]:
    return cast(TextResponder, event.responder).texts


class TransitionSource:
    def __init__(self, source: ui.ActionEventView) -> None:
        self.source = source


class LinkAccountService(InMemoryAccountService):
    def __init__(self) -> None:
        super().__init__()
        self.linked: list[tuple[int, str]] = []
        self.released: list[str] = []
        self.reservation_ttls: list[int] = []
        self.created_consents: list[PrivacyNoticeReceipt] = []
        self.granted: list[int] = []
        self.reservation = LinkReservation("held", NOW.add(minutes=5), LinkPreview(JAVA_UUID, "Notch"))

    @override
    async def get_or_create_identity(
        self,
        provider: IdentityProvider,
        subject: str,
        *,
        consent: PrivacyNoticeReceipt | None = None,
    ) -> Account:
        assert provider is IdentityProvider.DISCORD
        assert subject == str(AUTHOR_ID)
        assert consent is not None
        self.created_consents.append(consent)
        return Account(identities=(AccountIdentity.discord(AUTHOR_ID),), consent=consent, id=ACCOUNT_ID, created_at=NOW)

    @override
    async def reserve_minecraft_link(self, code: str, *, ttl_seconds: int = 120) -> LinkReservation:
        assert code == "abcd"
        self.reservation_ttls.append(ttl_seconds)
        return self.reservation

    @override
    async def link_minecraft_account(
        self, code: str, *, consent: PrivacyNoticeReceipt, reservation_token: str | None = None
    ) -> IdentityRefresh:
        actor = self.acting_actor()
        account_id = actor.require_account_id()
        del consent
        assert reservation_token == self.reservation.token
        self.linked.append((account_id, code))
        return IdentityRefresh(account_id, JAVA_UUID, "Notch")

    @override
    async def release_minecraft_link(self, code: str, reservation_token: str) -> None:
        assert reservation_token == self.reservation.token
        self.released.append(code)


class StaffRefreshService(InMemoryAccountService):
    def __init__(self, target: Account | None, refresh: IdentityRefresh) -> None:
        super().__init__()
        self.target = target
        self.refresh = refresh
        self.identity_reads: list[tuple[IdentityProvider, str]] = []
        self.refreshed: list[int] = []

    @override
    async def get_account_by_identity(self, provider: IdentityProvider, subject: str) -> Account | None:
        self.identity_reads.append((provider, subject))
        return self.target

    @override
    async def refresh_java_identity(self, account_id: int, *, java_uuid: UUID | None = None) -> IdentityRefresh:
        del java_uuid
        self.refreshed.append(account_id)
        return self.refresh


class MergeAccountService(InMemoryAccountService):
    def __init__(self) -> None:
        super().__init__()
        self.completed: list[tuple[int, str]] = []

    @override
    async def preview_merge(self, code: str) -> MergePreview:
        actor = self.acting_actor()
        surviving_account_id = actor.require_account_id()
        del surviving_account_id, code
        return MergePreview(UUID(int=8), ("Notch",), identity_count=2, build_count=3)

    @override
    async def complete_merge(self, code: str, *, now: Instant | None = None) -> AccountMerge:
        actor = self.acting_actor()
        surviving_account_id = actor.require_account_id()
        del now
        self.completed.append((surviving_account_id, code))
        return AccountMerge(surviving_account_id, 9, UUID(int=8), UUID(int=9))


def test_a_hidden_creator_page_still_opens_their_builds_but_cannot_be_followed() -> None:
    profile = PublicCreatorProfile(public_id=UUID(int=7), hidden=True, aliases=(CreditedAlias("Notch", 3),))

    tree_keys = set(keys(CreatorPage(profile, "Someone").render()))

    assert "builds" in tree_keys
    assert not {"follow", "credited-as"} & tree_keys


async def test_linking_runs_inside_the_workspace_and_refreshes_it() -> None:
    account = Account(
        identities=(DISCORD,), consent=PrivacyNoticeReceipt.grant_current(), id=ACCOUNT_ID, created_at=NOW
    )
    accounts = LinkAccountService()
    consent = ConsentCapture()

    async def authorize(_node: PermissionNode) -> bool:
        return False

    workspace = _workspace(
        accounts=accounts,
        actor_id=AUTHOR_ID,
        account=account,
        request_link_confirmation=consent,
        grants=Grants(frozenset(), authorize),
    )
    workspace._rebuild = no_refresh  # type: ignore[method-assign]
    event = notice_source(code="abcd")

    await workspace._link(event)

    assert accounts.linked == []
    assert consent.preview is accounts.reservation.preview
    assert consent.timeout == 120.0
    assert accounts.reservation_ttls == [120]

    assert consent.answered is not None
    await consent.answered(event, PrivacyNoticeReceipt.grant_current())

    assert accounts.linked == [(ACCOUNT_ID, "abcd")]
    assert accounts.released == []
    assert len(notices(event)) == 1
    assert "linked to **Notch**" in source_text(notices(event)[0])


async def test_link_reservation_is_released_once_when_consent_is_abandoned() -> None:
    account = Account(
        identities=(DISCORD,), consent=PrivacyNoticeReceipt.grant_current(), id=ACCOUNT_ID, created_at=NOW
    )
    accounts = LinkAccountService()
    consent = ConsentCapture()

    async def authorize(_node: PermissionNode) -> bool:
        return False

    workspace = _workspace(
        accounts=accounts,
        actor_id=AUTHOR_ID,
        account=account,
        request_link_confirmation=consent,
        grants=Grants(frozenset(), authorize),
    )
    workspace._rebuild = no_refresh  # type: ignore[method-assign]

    await workspace._link(notice_source(code="abcd"))
    assert consent.on_abandon is not None
    await consent.on_abandon()
    await consent.on_abandon()

    assert accounts.linked == []
    assert accounts.released == ["abcd"]


async def test_existing_account_links_without_a_separate_receipt_write() -> None:
    account = Account(
        identities=(DISCORD,), consent=PrivacyNoticeReceipt("older-notice", NOW), id=ACCOUNT_ID, created_at=NOW
    )
    accounts = LinkAccountService()
    consent = ConsentCapture()

    async def authorize(_node: PermissionNode) -> bool:
        return False

    workspace = _workspace(
        accounts=accounts,
        actor_id=AUTHOR_ID,
        account=account,
        request_link_confirmation=consent,
        grants=Grants(frozenset(), authorize),
    )
    workspace._rebuild = no_refresh  # type: ignore[method-assign]

    await workspace._link(notice_source(code="abcd"))
    assert accounts.granted == []
    assert consent.answered is not None
    await consent.answered(notice_source(), PrivacyNoticeReceipt.grant_current())

    assert accounts.granted == []
    assert accounts.linked == [(ACCOUNT_ID, "abcd")]


async def test_staff_refresh_rechecks_permission_before_reading_the_member() -> None:
    target = Account(
        identities=(AccountIdentity.discord(999),), consent=PrivacyNoticeReceipt.grant_current(), id=99, created_at=NOW
    )
    accounts = StaffRefreshService(target, IdentityRefresh(99, JAVA_UUID, "Notch"))

    async def authorize(_node: PermissionNode) -> bool:
        return False

    workspace = _workspace(
        accounts=accounts,
        actor_id=AUTHOR_ID,
        account=None,
        request_link_confirmation=no_consent_request,
        grants=Grants(frozenset({ACCOUNT_IDENTITY_REFRESH_ANY}), authorize),
    )
    event = notice_source(user=discord.Object(id=999))

    await workspace._refresh_member_identity(event)

    assert accounts.identity_reads == []
    assert "no longer allowed" in source_text(notices(event)[0])


async def test_merge_requires_the_workspace_decision() -> None:
    account = Account(
        identities=(DISCORD,), consent=PrivacyNoticeReceipt.grant_current(), id=ACCOUNT_ID, created_at=NOW
    )
    accounts = MergeAccountService()

    async def authorize(_node: PermissionNode) -> bool:
        return False

    workspace = _workspace(
        accounts=accounts,
        actor_id=AUTHOR_ID,
        account=account,
        request_link_confirmation=no_consent_request,
        grants=Grants(frozenset(), authorize),
    )
    submit = notice_source(code="merge-me")

    await workspace._request_merge(submit)

    assert accounts.completed == []
    assert workspace._merge_decision is not None
    workspace._rebuild = no_refresh  # type: ignore[method-assign]
    source = notice_source()
    await workspace._finish_merge(cast(Any, TransitionSource(source)), "confirm")
    assert accounts.completed == [(ACCOUNT_ID, "merge-me")]


def _account_panel(profile: AccountProfile) -> AccountOverview:
    panel = _overview(
        accounts=_seeded(DISCORD),
        account_id=ACCOUNT_ID,
        actor_id=AUTHOR_ID,
    )
    panel._profile = profile
    return panel


async def test_profile_editor_commit_persists_and_returns_to_account_panel() -> None:
    panel = _account_panel(AccountProfile.empty(ACCOUNT_ID))
    panel._refresh = no_refresh  # type: ignore[method-assign]
    draft = ProfileEditor(panel._profile, save=panel._save_profile, close=panel._close_profile_editor)
    component = draft.editor
    panel._profile_editor = draft
    editor = cast(widgets.Editor, component.machine)
    staged = editor.transition(
        component.machine_state,
        "submit:profile",
        submitted={"display_name": "Builder", "pronouns": None, "bio": "Hello"},
    )
    committed = editor.transition(staged, "save")
    source = notice_source()

    assert component.on_change is not None
    with transaction():
        await component.on_change(widgets.TransitionEvent(cast(Any, source), "save", staged, committed))

    assert stored(panel).profiles[ACCOUNT_ID].display_name == "Builder"
    assert panel._profile_editor is None
    assert len(notices(source)) == 1


class _Recorder:
    """A challenge presenter that keeps the question instead of showing it."""

    def __init__(self) -> None:
        self.requests: list[Any] = []

    async def present(self, request: Any) -> None:
        self.requests.append(request)


def _linked_panel() -> tuple[AccountOverview, _Recorder, FakeAccountRepository, MessageRoot]:
    accounts = _seeded(DISCORD, JAVA)
    panel = _overview(
        accounts=accounts,
        account_id=ACCOUNT_ID,
        actor_id=AUTHOR_ID,
    )
    panel._profile = AccountProfile.empty(ACCOUNT_ID)
    panel._identities = (DISCORD, JAVA)
    panel.selected_id = JAVA.id
    panel._refresh = no_refresh  # type: ignore[method-assign]
    presenter = _Recorder()
    message_root = MessageRoot(panel, access=Everyone(), timeout=None, challenge=presenter)
    commit_render(message_root)
    return panel, presenter, accounts.repository, message_root


async def test_agreeing_to_the_question_removes_the_identity() -> None:
    panel, presenter, accounts, message_root = _linked_panel()
    await message_root.dispatch("unlink", interaction_harness(user_id=AUTHOR_ID))

    await presenter.requests[0].approve()

    assert accounts.accounts[ACCOUNT_ID].identities == (DISCORD,)


async def test_declining_the_question_removes_nothing() -> None:
    panel, presenter, accounts, message_root = _linked_panel()
    await message_root.dispatch("unlink", interaction_harness(user_id=AUTHOR_ID))

    await presenter.requests[0].decline()

    assert accounts.accounts[ACCOUNT_ID].identities == (DISCORD, JAVA)
