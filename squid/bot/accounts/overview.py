"""Render account identities, visibility controls, and an editable creator profile.

Identity and profile data are reloaded from the account service. Changes that
need current consent continue from a separate prompt so the panel does not hold
its UI action transaction open while the user reads the notice.
"""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Protocol, override
from uuid import UUID

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.creator_page import CreatorPage
from squid.bot.accounts.profile_editor import ProfileEditor
from squid.bot.accounts.profile_render import identity_label as _identity_label
from squid.bot.accounts.profile_render import own_profile_avatar, own_profile_fields, provider_label
from squid.bot.edit_controller import EditController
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
from squid_i18n import md_tr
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


class AccountOverview(ui.Component[ComponentsV2Target, Request]):
    """Edit one account's profile and choose which linked identities appear publicly.

    Used as the overview within AccountWorkspace. Identity visibility changes are
    saved immediately; profile fields stay in the editor until Save profile.
    """

    selected_id: int | None = ui.state(None)
    _revision: int = ui.state(1)
    # Reload these values on mount instead of restoring stale service data from a snapshot.
    _identities: tuple[AccountIdentity, ...] = ui.state(())
    # No default: the empty profile needs this instance's account id.
    _profile: AccountProfile = ui.state()
    _public_id: UUID | None = ui.state(None)
    _profile_editor: ProfileEditor | None = ui.state(None, opaque=True)

    def __init__(
        self,
        *,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        account_id: int,
        actor_id: int,
        discord_username: str | None = None,
        on_access_changed: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._account_id = account_id
        self._actor_id = actor_id
        self._discord_username = discord_username
        self._on_access_changed = on_access_changed
        self._profile = AccountProfile.empty(account_id)
        self._profile_editor = None
        self.edits = EditController(client, actor, self._refresh)

    @override
    async def on_load(self) -> None:
        await self._refresh()

    async def _refresh(self) -> None:
        """Reload account and profile data, clearing a selection that is no longer displayed."""
        snapshot = await (await self.edits.application()).accounts.editor_snapshot(self._account_id)
        self._revision = snapshot.account.revision
        self._identities = snapshot.account.identities
        self._profile = snapshot.profile
        self._public_id = snapshot.account.public_account_id
        if self.selected is None:
            self.selected_id = None

    @property
    def selected(self) -> AccountIdentity | None:
        return next((identity for identity in self._identities if identity.id == self.selected_id), None)

    @property
    def page_hidden(self) -> bool:
        return self._profile.hidden

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        if self._profile_editor is not None:
            return (self._profile_editor,)
        fields = self._fields()
        footer = self._footer()
        media = own_profile_avatar(self._profile, self._identities)
        extra_media = media[1:]
        nodes: list[ui.LayoutNode[ComponentsV2Target, Request]] = [
            ui.section(
                # Shorten the bio before reducing the identity fields or footer.
                self._profile.bio and ui.paragraph(self._profile.bio).truncate(),
                ui.fields(*fields),
                bool(extra_media) and ui.media(*extra_media, key="media"),
                footer and ui.note(footer),
                title=ui.heading(self._profile.display_name or tr(t"account-view-creator-profile = Creator profile")),
                thumbnail=media[0] if media else None,
            )
        ]
        identity = self.selected
        if self._identities:
            nodes.extend(
                (
                    ui.note(
                        tr(
                            t"account-view-select-linked-account = Select a linked account to change its visibility or unlink it."
                        )
                    ),
                    ui.choices(
                        *(
                            ui.choice(
                                self._picker_label(linked),
                                key=str(linked.id),
                                description=self._identity_visibility(linked),
                            )
                            for linked in self._identities
                            # ORM identity columns may still be None before flush.
                            if linked.id is not None  # pyright: ignore[reportUnnecessaryComparison]
                        ),
                        key="identity",
                        selection=(str(self.selected_id),) if self.selected_id is not None else (),
                        on_change=self._selection_changed,
                    ).windowed(),
                )
            )
        nodes.append(
            ui.actions(
                ui.action(
                    tr(t"account-view-edit-page = Edit profile"),
                    self._edit_page,
                    key="edit_page",
                    emphasis=ui.semantic.Emphasis.STRONG,
                ),
                ui.toggle(
                    tr(t"account-view-creator-page = Profile"),
                    key="page_visibility",
                    on=not self.page_hidden,
                    on_change=self._toggle_page,
                    on_label=tr(t"account-view-shown = Public"),
                    off_label=tr(t"account-view-hidden-2 = Hidden"),
                ),
                # Strangers see a filtered projection, so check visibility changes on the real page.
                self._public_id is not None
                and ui.routed_action(
                    tr(t"account-view-public-page = View public page"),
                    CreatorPage.open.custom_id(public_id=self._public_id),
                    key="public_page",
                ),
                identity is not None
                and ui.toggle(
                    tr(t"account-view-selected-identity = Account"),
                    key="identity_visibility",
                    on=identity.is_public,
                    on_change=self._toggle_identity,
                    on_label=tr(t"account-view-shown-on-page = Shown"),
                    off_label=tr(t"account-view-hidden-from-page = Hidden"),
                ),
                bool(self._identities)
                and ui.action(
                    tr(t"account-view-unlink = Unlink account"),
                    ui.command(
                        partial(self._unlink, identity, self._revision),
                        guard=widgets.guards.confirm(self._unlink_warning(identity)),
                    ),
                    key="unlink",
                    tone=ui.Tone.DANGER,
                    available=identity is not None,
                ),
                key="profile-actions",
                overflow=ui.semantic.ControlOverflow.WRAP,
            )
        )
        nodes.extend(self.edits.refresh_controls())
        return nodes

    async def _selection_changed(self, event: ChoiceEvent) -> None:
        self.selected_id = int(event.selected[0])

    async def _toggle_identity(self, event: ToggleEvent) -> None:
        identity = self.selected
        if identity is None or identity.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            return
        identity_id, is_public = identity.id, event.value

        async def apply() -> None:
            await self.edits.bind(VISIBILITY_EDIT, account_target(self._account_id), self._revision).save(
                EditValues.of({"identity_id": identity_id, "is_public": is_public}),
                tr(t"account-history-visibility = Change identity visibility"),
            )

        await apply()

    async def _toggle_page(self, event: ToggleEvent) -> None:
        hidden = not event.value

        async def apply() -> None:
            await self._save_profile(ProfileUpdate(hidden=hidden))

        await apply()

    async def _unlink(self, identity: AccountIdentity | None, revision: int, event: PressEvent) -> None:
        """Only unlink the identity shown in the approved prompt."""
        if identity is None or identity.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            return
        if identity.id != self.selected_id or revision != self._revision:
            return
        await event.acknowledge()
        await self.edits.bind(UNLINK_EDIT, account_target(self._account_id), revision).save(
            EditValues.of({"identity_id": identity.id}), tr(t"account-history-unlink = Unlink identity")
        )
        if identity.discord_id == self._actor_id and self._on_access_changed is not None:
            await self._on_access_changed()
        removed_label = _identity_label(identity)
        await event.notice(
            md_tr(
                t"account-identity-unlinked = Unlinked {removed_label}. Any build credit you hold is unaffected.",
            )
        )

    async def _edit_page(self, event: PressEvent) -> None:
        async def apply() -> None:
            self._profile_editor = ProfileEditor(
                self._profile,
                save=self.edits.bind(PROFILE_EDIT, account_target(self._account_id), self._revision).writer(
                    ProfileValues.patch, tr(t"account-history-profile = Edit profile")
                ),
                close=self._close_profile_editor,
            )

        await apply()

    def _close_profile_editor(self) -> None:
        self._profile_editor = None

    async def _save_profile(self, update: ProfileUpdate) -> None:
        await self.edits.bind(PROFILE_EDIT, account_target(self._account_id), self._revision).save(
            ProfileValues.patch(update), tr(t"account-history-profile = Edit profile")
        )

    def _fields(self) -> list[ui.semantic.Field]:
        fields = own_profile_fields(self._profile)
        fields += [ui.field(_identity_label(identity), self.identity_detail(identity)) for identity in self._identities]
        if not fields:
            fields.append(
                ui.field(
                    tr(t"account-view-linked-accounts = Linked accounts"),
                    tr(t"account-view-none-yet = _None yet._"),
                )
            )
        # The creator page's visibility is shown on its toggle, so it is not repeated here.
        return fields

    def _picker_label(self, identity: AccountIdentity) -> ui.TextLike:
        provider = provider_label(identity.provider)
        name = identity.display_name or identity.subject
        if identity.provider is IdentityProvider.DISCORD and identity.discord_id == self._actor_id:
            name = self._discord_username or identity.display_name
            if name is None:
                return tr(t"account-view-current-discord = Your Discord account")
        return md_tr(t"account-view-account-option = {provider} — {name}")

    @staticmethod
    def _identity_visibility(identity: AccountIdentity) -> ui.TextLike:
        return (
            tr(t"account-view-shown-publicly = Shown on your profile")
            if identity.is_public
            else tr(t"account-view-hidden = Hidden from your profile")
        )

    def identity_detail(self, identity: AccountIdentity) -> ui.TextLike:
        visibility = self._identity_visibility(identity)
        age = (
            ui.md(discord.utils.format_dt(identity.verified_at.to_stdlib(), style="R"))
            if identity.verified_at is not None
            else tr(t"account-view-unknown = unknown")
        )
        return md_tr(t"account-view-verified = {visibility} · verified {age}")

    def _unlink_warning(self, identity: AccountIdentity | None) -> ui.TextLike:
        if identity is None:
            return tr(t"account-view-remove-this-linked-account = Remove this linked account?")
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

    def _footer(self) -> ui.TextLike | None:
        if self.page_hidden:
            return tr(
                t"account-hidden-page-credit-note = Your profile is hidden. Your credited names still appear on your builds."
            )
        return None
