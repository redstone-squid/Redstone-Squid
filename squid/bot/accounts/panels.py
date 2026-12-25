"""Edit an account's creator profile and its linked identities.

Both panels read one `AccountSnapshot`, so a save from either expects the revision
the other last saw. Changes that need current consent continue from a separate
prompt so a panel does not hold its UI action transaction open while the user
reads the notice.
"""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Protocol, override
from uuid import UUID

from whenever import Instant

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.creator_page import CreatorPage
from squid.bot.accounts.profile_editor import ProfileEditor
from squid.bot.accounts.profile_render import identity_label as _identity_label
from squid.bot.accounts.profile_render import own_profile_avatar, own_profile_fields, provider_label
from squid.bot.edit_controller import BoundEdit, EditController
from squid.bot.ui import tr
from squid.core.accounts.application.edits import (
    PROFILE_EDIT,
    UNLINK_EDIT,
    VISIBILITY_EDIT,
    ProfileValues,
    account_target,
)
from squid.core.accounts.domain import (
    IdentityProvider,
    LinkPreview,
    PrivacyNoticeReceipt,
    ProfileUpdate,
)
from squid.core.accounts.models import AccountIdentity, AccountProfile
from squid.core.actors import Actor
from squid.core.edits.domain import EditValues
from squid_i18n import md_tr, timestamp_text
from squid_ui.ext.discord import ActionEvent, ChoiceEvent, PressEvent, Request, ToggleEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


type LinkConfirmationAnswer = Callable[[ActionEvent, PrivacyNoticeReceipt | None], Awaitable[None]]


class LinkConfirmationRequest(Protocol):
    """Open a consent prompt whose mount owns any unanswered cleanup."""

    def __call__(
        self,
        event: ActionEvent,
        answered: LinkConfirmationAnswer,
        *,
        preview: LinkPreview,
        on_abandon: Callable[[], Awaitable[None]] | None = None,
        timeout: float = 120.0,
    ) -> Awaitable[bool]: ...


class AccountSnapshot(ui.Reactive):
    """One account's profile and identities, which share a revision."""

    revision: int = ui.state(1)
    identities: tuple[AccountIdentity, ...] = ui.state(())
    # No default: the empty profile needs this instance's account id.
    profile: AccountProfile = ui.state()
    public_id: UUID | None = ui.state(None)
    joined: Instant | None = ui.state(None)

    def __init__(self, client: RedstoneSquid, actor: Callable[[], Awaitable[Actor]], account_id: int) -> None:
        self.account_id = account_id
        self.profile = AccountProfile.empty(account_id)
        self.edits = EditController(client, actor, self.refresh)

    async def refresh(self) -> None:
        snapshot = await (await self.edits.application()).accounts.editor_snapshot(self.account_id)
        self.revision = snapshot.account.revision
        self.identities = snapshot.account.identities
        self.profile = snapshot.profile
        self.public_id = snapshot.account.public_account_id
        self.joined = snapshot.account.created_at

    def bind(self, kind: str) -> BoundEdit:
        """Prepare an edit that expects the revision on screen."""
        return self.edits.bind(kind, account_target(self.account_id), self.revision)

    async def save_profile(self, update: ProfileUpdate) -> None:
        await self.bind(PROFILE_EDIT).save(ProfileValues.patch(update), tr(t"account-history-profile = Edit profile"))


class ProfilePanel(ui.Component[ComponentsV2Target, Request]):
    """Show the creator profile, edit it, and choose whether it is public."""

    _profile_editor: ProfileEditor | None = ui.state(None, opaque=True)

    def __init__(self, account: AccountSnapshot) -> None:
        self.account = account

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        if self._profile_editor is not None:
            return (self._profile_editor,)
        profile = self.account.profile
        media = own_profile_avatar(profile, self.account.identities)
        fields = own_profile_fields(profile)
        empty = not (profile.display_name or profile.bio or fields)
        return (
            ui.section(
                # Shorten the bio before the fields or notes.
                profile.bio and ui.paragraph(profile.bio).truncate(),
                ui.fields(*fields),
                len(media) > 1 and ui.media(*media[1:], key="media"),
                empty
                and ui.note(
                    tr(t"account-profile-empty = Add a display name, pronouns, a bio or links with Edit profile.")
                ),
                self._joined(),
                profile.hidden
                and ui.note(
                    tr(
                        t"account-hidden-page-credit-note = Your profile is hidden. "
                        t"Your credited names still appear on your builds."
                    )
                ),
                title=ui.heading(profile.display_name or tr(t"account-view-creator-profile = Creator profile")),
                thumbnail=media[0] if media else None,
            ),
            ui.actions(
                ui.action(
                    tr(t"account-view-edit-page = Edit profile"),
                    self._edit,
                    key="edit_page",
                    emphasis=ui.semantic.Emphasis.STRONG,
                ),
                ui.toggle(
                    tr(t"account-view-creator-page = Profile"),
                    key="page_visibility",
                    on=not profile.hidden,
                    on_change=self._toggle_hidden,
                    on_label=tr(t"account-view-shown = Public"),
                    off_label=tr(t"account-view-hidden-2 = Hidden"),
                ),
                # Strangers see a filtered projection, so check visibility changes on the real page.
                self.account.public_id is not None
                and ui.routed_action(
                    tr(t"account-view-public-page = View public page"),
                    CreatorPage.open.custom_id(public_id=self.account.public_id),
                    key="public_page",
                ),
                key="profile-actions",
                overflow=ui.semantic.ControlOverflow.WRAP,
            ),
            *self.account.edits.refresh_controls(),
        )

    def _joined(self) -> ui.LayoutNode[ComponentsV2Target, Request] | None:
        if self.account.joined is None:
            return None
        joined = timestamp_text(self.account.joined.to_stdlib(), style="D")
        return ui.note(md_tr(t"account-joined = Joined {joined}"))

    async def _toggle_hidden(self, event: ToggleEvent) -> None:
        await self.account.save_profile(ProfileUpdate(hidden=not event.value))

    async def _edit(self, event: PressEvent) -> None:
        self._profile_editor = ProfileEditor(
            self.account.profile,
            save=self.account.bind(PROFILE_EDIT).writer(
                ProfileValues.patch, tr(t"account-history-profile = Edit profile")
            ),
            close=self._close_editor,
        )

    def _close_editor(self) -> None:
        self._profile_editor = None


class LinkedAccounts(ui.Component[ComponentsV2Target, Request]):
    """List linked identities, choose which appear on the profile, and unlink them."""

    selected_id: int | None = ui.state(None)

    def __init__(
        self,
        account: AccountSnapshot,
        *,
        actor_id: int,
        discord_username: str | None = None,
        on_access_changed: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.account = account
        self._actor_id = actor_id
        self._discord_username = discord_username
        self._on_access_changed = on_access_changed

    @property
    def selected(self) -> AccountIdentity | None:
        return next((identity for identity in self.account.identities if identity.id == self.selected_id), None)

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        identities = self.account.identities
        identity = self.selected
        heading = ui.heading(tr(t"account-view-linked-accounts = Linked accounts"))
        if not identities:
            return (ui.section(ui.paragraph(md_tr(t"account-view-none-yet = _None yet._")), title=heading),)
        nodes: list[ui.LayoutNode[ComponentsV2Target, Request]] = [
            ui.section(
                ui.paginated(
                    *(ui.fields(ui.field(_identity_label(linked), self._detail(linked))) for linked in identities),
                    key="identities",
                    title="",
                    page_size=10,
                ),
                title=heading,
            ),
            ui.choices(
                *(
                    ui.choice(self._picker_label(linked), key=str(linked.id), description=self._visibility(linked))
                    for linked in identities
                    # ORM identity columns may still be None before flush.
                    if linked.id is not None  # pyright: ignore[reportUnnecessaryComparison]
                ),
                key="identity",
                placeholder=tr(t"account-view-choose-linked-account = Choose an account to show, hide or unlink"),
                selection=(str(self.selected_id),) if identity is not None else (),
                on_change=self._select,
            ).windowed(),
        ]
        if identity is not None:
            nodes.append(self._identity_actions(identity))
        return nodes

    def _identity_actions(self, identity: AccountIdentity) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return ui.action_row(
            ui.toggle(
                tr(t"account-view-on-profile = On profile"),
                key="identity_visibility",
                on=identity.is_public,
                on_change=partial(self._toggle_public, identity),
                on_label=tr(t"account-view-shown-on-page = Shown"),
                off_label=tr(t"account-view-hidden-from-page = Hidden"),
            ),
            ui.action(
                tr(t"account-view-unlink = Unlink account"),
                ui.command(
                    partial(self._unlink, identity, self.account.revision),
                    guard=widgets.guards.confirm(self._unlink_warning(identity)),
                ),
                key="unlink",
                tone=ui.Tone.DANGER,
            ),
        )

    async def _select(self, event: ChoiceEvent) -> None:
        self.selected_id = int(event.selected[0])

    async def _toggle_public(self, identity: AccountIdentity, event: ToggleEvent) -> None:
        await self.account.bind(VISIBILITY_EDIT).save(
            EditValues.of({"identity_id": identity.id, "is_public": event.value}),
            tr(t"account-history-visibility = Change identity visibility"),
        )

    async def _unlink(self, identity: AccountIdentity, revision: int, event: PressEvent) -> None:
        """Only unlink the identity shown in the approved prompt."""
        if identity.id != self.selected_id or revision != self.account.revision:
            await event.notice(
                tr(
                    t"account-unlink-stale = Nothing was unlinked, because your account or selection changed "
                    t"before you confirmed. Please try again."
                )
            )
            return
        await event.acknowledge()
        await self.account.bind(UNLINK_EDIT).save(
            EditValues.of({"identity_id": identity.id}), tr(t"account-history-unlink = Unlink identity")
        )
        self.selected_id = None
        if identity.discord_id == self._actor_id and self._on_access_changed is not None:
            await self._on_access_changed()
        removed_label = _identity_label(identity)
        await event.notice(
            md_tr(t"account-identity-unlinked = Unlinked {removed_label}. Any build credit you hold is unaffected.")
        )

    def _picker_label(self, identity: AccountIdentity) -> ui.TextLike:
        provider = provider_label(identity.provider)
        name = identity.display_name or identity.subject
        if identity.provider is IdentityProvider.DISCORD and identity.discord_id == self._actor_id:
            name = self._discord_username or identity.display_name
            if name is None:
                return tr(t"account-view-current-discord = Your Discord account")
        return md_tr(t"account-view-account-option = {provider} — {name}")

    @staticmethod
    def _visibility(identity: AccountIdentity) -> ui.TextLike:
        return (
            tr(t"account-view-shown-publicly = Shown on your profile")
            if identity.is_public
            else tr(t"account-view-hidden = Hidden from your profile")
        )

    def _detail(self, identity: AccountIdentity) -> ui.TextLike:
        visibility = self._visibility(identity)
        age = (
            timestamp_text(identity.verified_at.to_stdlib(), style="R")
            if identity.verified_at is not None
            else tr(t"account-view-unknown = unknown")
        )
        return md_tr(t"account-view-verified = {visibility} · verified {age}")

    def _unlink_warning(self, identity: AccountIdentity) -> ui.TextLike:
        identity_label = _identity_label(identity)
        warning = md_tr(
            t"account-linked-identity-remove-warning = Remove {identity_label}? Any build credit you hold "
            t"is unaffected.",
        )
        if identity.provider is IdentityProvider.DISCORD and identity.discord_id == self._actor_id:
            consequence = tr(
                t"account-discord-unlink-warning = This is the Discord account you "
                t"are using now. The bot will stop recognising you here."
            )
            return md_tr(t"account-view-value = {warning} {consequence}")
        return warning
