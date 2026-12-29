"""Private display, indexing and notification settings for the Discord reader."""

from functools import partial
from typing import Any, Literal, Self, cast, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.actors import user_install_only
from squid.bot.app import RedstoneSquid
from squid.bot.notifications_view import NotificationPanel
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.settings.screen import FOLLOW_DISCORD, SettingsPanel
from squid.bot.utils.permissions import Grants, enforce
from squid.core.accounts.domain import IdentityProvider
from squid.core.catalogue.domain.baseline import BaselinePreferences
from squid.core.i18n import localization_for, tr
from squid.core.permissions.domain.catalogue import SETTINGS_SERVER_EDIT, SETTINGS_SERVER_VIEW, SETTINGS_VOTING_EDIT
from squid_ui.ext.discord import ChoiceEvent, PressEvent, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.routing import RouteRef

# The account workspace links back here.
lazy from squid.bot.accounts.workspace import AccountWorkspace

router = AppRoutes()
SERVER_GRANTS = (SETTINGS_SERVER_VIEW, SETTINGS_SERVER_EDIT, SETTINGS_VOTING_EDIT)
type SettingsTab = Literal["display", "indexing", "notifications"]
INDEXING_DESCRIPTION = tr(
    t"discord-indexing-description = Automatic indexing adds your builds from all participating Discord channels to the catalogue "
    t"and copies their attachments. Turning it off stops future indexing. Builds already in the catalogue stay there."
)


class PersonalSettings(Screen[None, Any, RedstoneSquid]):
    """Settings for how Squid treats the reader. Profile and credits live in the account workspace.

    Display preferences work before account creation. Turning indexing on creates an account;
    notifications ask for one.
    """

    policy = ResponseSpec(audience="personal", timeout=300, session=SessionSpec("personal-settings"))

    def __init__(
        self,
        request: AppRequest,
        *,
        account_id: int | None,
        show_server: bool,
        tab: SettingsTab,
    ) -> None:
        self.show_server = show_server
        self.tabs = widgets.Tabs[ComponentsV2Target, AppRequest](
            (
                widgets.Tab("display", tr(t"personal-display = Display"), DisplayPreferences(request)),
                widgets.Tab("indexing", tr(t"personal-indexing = Indexing"), IndexingPreference(request)),
                widgets.Tab(
                    "notifications",
                    tr(t"account-workspace-notifications = Notifications"),
                    PersonalNotifications(request, account_id),
                ),
            ),
            key="settings-tabs",
            initial=tab,
            title=tr(t"personal-settings = Personal settings"),
        )

    @router.route("/settings", fragment="tab")
    @classmethod
    async def open(cls, request: AppRequest, tab: SettingsTab | None = None) -> Self:
        actor = await request.client.actors.resolve(request, refresh=True)
        show_server = actor.guild_id is not None and bool((await Grants.load(request, *SERVER_GRANTS)).held)
        return cls(request, account_id=actor.account_id, show_server=show_server, tab=tab or "display")

    @override
    def resume_at(self) -> RouteRef:
        return PersonalSettings.open.bind(tab=cast(SettingsTab, self.tabs.machine_state.selected))

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        return (
            self.tabs,
            ui.actions(
                ui.action(
                    tr(t"account-workspace-account = Account"),
                    AccountWorkspace.open.bind(),
                    key="account",
                    in_place=True,
                ),
                self.show_server
                and ui.action(
                    tr(t"bot-settings-view-server-settings = Server settings"),
                    open_server_settings.bind(),
                    key="server-settings",
                    in_place=True,
                ),
                key="switch-settings",
                overflow="menu",
            ),
        )


class DisplayPreferences(ui.Component[ComponentsV2Target, AppRequest]):
    locale: str | None = ui.state(None)
    titles: BaselinePreferences | None = ui.state(None, opaque=True)

    def __init__(self, request: AppRequest) -> None:
        self.request = request

    @override
    async def on_load(self) -> None:
        client = self.request.client
        settings = client.application_for(await client.actors.resolve(self.request)).settings
        self.locale = await settings.personal_locale()
        self.titles = await settings.baseline_preferences()

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        if self.titles is None:
            return ()
        default = self.titles.resolve(None)
        names = ", ".join(item.name for item in default.restrictions) if default else ""
        options = [
            ui.choice(tr(t"personal-title-default = Use catalogue default"), key="default"),
            ui.choice(tr(t"personal-title-full = Show all restrictions"), key="full"),
        ]
        selected = "default" if self.titles.selection is None else "full"
        if self.titles.selection:
            selected = "custom"
            options.append(ui.choice(tr(t"personal-title-custom = Custom selection"), key=selected))
        return (
            ui.heading(tr(t"personal-language = Language for private replies")),
            ui.choices(
                ui.choice(tr(t"bot-settings-view-follow-discord = Follow Discord"), key=FOLLOW_DISCORD),
                ui.choice("English", key="en"),
                ui.choice("简体中文", key="zh-CN"),
                key="language",
                selection=(self.locale or FOLLOW_DISCORD,),
                on_change=self._language,
            ),
            ui.heading(tr(t"personal-titles = Catalogue titles")),
            ui.paragraph(
                tr(
                    t"personal-title-omitted = By default, titles omit {names}. This choice applies to private searches."
                )
                if names
                else tr(
                    t"personal-title-ordinary = The catalogue currently shows all restrictions. This choice applies to private searches."
                )
            ),
            ui.choices(*options, key="titles", selection=(selected,), on_change=self._titles),
        )

    async def _language(self, event: ChoiceEvent[RedstoneSquid]) -> None:
        request = event.context
        assert request.root is not None and request.interaction is not None
        locale = None if event.selected[0] == FOLLOW_DISCORD else event.selected[0]
        await request.client.current_application().settings.save_personal_locale(locale)
        self.locale = locale
        request.root.localize(localization_for(locale or str(request.interaction.locale)))

    async def _titles(self, event: ChoiceEvent[RedstoneSquid]) -> None:
        if event.selected[0] == "custom":
            return
        request = event.context
        reader = await request.client.actors.resolve(request, refresh=True)
        settings = request.client.application_for(reader).settings
        await settings.save_title_preference(None if event.selected[0] == "default" else ())
        self.titles = await settings.baseline_preferences()


class IndexingPreference(ui.Component[ComponentsV2Target, AppRequest]):
    enabled: bool | None = ui.state(None)

    def __init__(self, request: AppRequest) -> None:
        self.request = request

    @override
    async def on_load(self) -> None:
        account = await self.request.client.current_application().accounts.get_account_by_identity(
            IdentityProvider.DISCORD, str(self.request.user.id)
        )
        self.enabled = account is not None and account.discord_build_indexing_enabled

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        if self.enabled is None:
            return ()
        return (
            ui.heading(tr(t"discord-indexing-heading = Automatically index my Discord builds")),
            ui.paragraph(INDEXING_DESCRIPTION),
            ui.choices(
                ui.choice(tr(t"personal-indexing-on = On"), key="on"),
                ui.choice(tr(t"personal-indexing-off = Off"), key="off"),
                key="indexing",
                selection=("on" if self.enabled else "off",),
                on_change=self._changed,
            ),
        )

    async def _changed(self, event: ChoiceEvent[RedstoneSquid]) -> None:
        enabled = event.selected[0] == "on"
        request = event.context
        actor = await request.client.actors.resolve(request, refresh=True)
        await request.client.application_for(actor).accounts.set_discord_build_indexing(enabled=enabled)
        self.enabled = enabled


class PersonalNotifications(ui.Component[ComponentsV2Target, AppRequest]):
    panel: NotificationPanel | None = ui.state(None, opaque=True)

    def __init__(self, request: AppRequest, account_id: int | None) -> None:
        self.client = request.client
        self.actor = partial(request.client.actors.resolve, request, refresh=True)
        if account_id is not None:
            self.panel = NotificationPanel(client=self.client, actor=self.actor, account_id=account_id)

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, AppRequest]:
        if self.panel is not None:
            return (self.panel,)
        return (
            ui.paragraph(
                tr(
                    t"account-workspace-notifications-setup-help = Create an account to access your inbox, follows, and delivery settings."
                )
            ),
            ui.actions(
                ui.action(
                    tr(t"account-workspace-review-privacy-notice = Create account"), self._create, key="create-account"
                ),
                key="account-setup",
                overflow="menu",
            ),
        )

    async def _create(self, event: PressEvent[RedstoneSquid]) -> None:
        account_id = await ensure_account(event.context)
        self.panel = NotificationPanel(client=self.client, actor=self.actor, account_id=account_id)


@router.route("/server-settings")
async def open_server_settings(request: AppRequest) -> SettingsPanel:
    guild = request.guild
    if guild is None or user_install_only(request.interaction):
        raise ScreenUnavailable(
            tr(t"server-settings-unavailable = Open server settings in a server where Squid is installed.")
        )
    await enforce(request, *SERVER_GRANTS, mode="any")
    return SettingsPanel(
        client=request.client,
        actor=partial(request.client.actors.resolve, request, refresh=True),
        guild=guild,
        grants=await Grants.load(request, *SERVER_GRANTS),
        owner_guild_id=request.client.owner_server_id,
        personal_settings=PersonalSettings.open.bind(),
    )
