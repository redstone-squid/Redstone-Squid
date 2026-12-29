"""Interactive Components V2 rendering for server settings."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, cast, override

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.diagnostics.permissions import GuildPermissionDiagnostics
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.i18n import localization_for
from squid.bot.settings.vote_emoji_editor import VoteEmojiEditor
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import Actor
from squid.core.edits.domain import EditTarget, EditValues
from squid.core.i18n import SUPPORTED_LOCALES
from squid.core.permissions.domain.catalogue import (
    SETTINGS_SERVER_EDIT,
    SETTINGS_SERVER_VIEW,
    SETTINGS_VOTING_EDIT,
    STARBOARD_BOARD_VIEW,
)
from squid.core.settings.application.edits import GUILD_EDIT
from squid.core.settings.domain import ScalarChannelSetting
from squid.core.settings.domain.guild import CHANNEL_FIELDS, GuildSettings
from squid.core.voting.domain import (
    DEFAULT_VOTE_MENU,
    EmojiPreset,
    RoleWeight,
    VoteKind,
    VoteMenu,
)
from squid.core.voting.domain.models import VoteConfiguration
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid_i18n import NUMBER, Text, emoji_text, md_tr
from squid_ui.ext.discord import (
    ChoiceEvent,
    MessageRoot,
    PressEvent,
    Request,
    ResponseSpec,
    ScopeKind,
    Screen,
    ScreenResultEvent,
    SessionSpec,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.routing import RouteRef

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

SESSION_SECONDS = 300

FOLLOW_DISCORD = "-"
"""The locale select's "no override" value; an empty select value is not sendable."""

CHANNEL_SETTINGS: tuple[ScalarChannelSetting, ...] = ("Smallest", "Fastest", "First", "Builds", "Vote")
"""Every channel setting, in the order the panel offers them."""

CONVERSATION_TYPES = (
    ui.entity.ConversationType.GUILD_TEXT,
    ui.entity.ConversationType.GUILD_ANNOUNCEMENT,
    ui.entity.ConversationType.GUILD_VOICE,
    ui.entity.ConversationType.GUILD_STAGE_VOICE,
    ui.entity.ConversationType.GUILD_PUBLIC_THREAD,
    ui.entity.ConversationType.GUILD_PRIVATE_THREAD,
    ui.entity.ConversationType.GUILD_ANNOUNCEMENT_THREAD,
)
"""What `GuildMessageable` admits, as channel types a picker can offer."""

SETTING_LABELS: dict[ScalarChannelSetting, Text] = {
    "Smallest": tr(t"bot-settings-view-smallest-record-builds = Smallest-record builds"),
    "Fastest": tr(t"bot-settings-view-fastest-record-builds = Fastest-record builds"),
    "First": tr(t"bot-settings-view-first-of-a-kind-builds = First-of-a-kind builds"),
    "Builds": tr(t"bot-settings-view-confirmed-builds = Approved builds"),
    "Vote": tr(t"bot-settings-view-builds-awaiting-review = Builds awaiting review"),
}
"""What each channel setting is for, named rather than title-cased so it translates."""

KIND_LABELS: dict[VoteKind, Text] = {
    VoteKind.BUILD: tr(t"bot-settings-view-build-reviews = Build reviews"),
    VoteKind.BUILD_EDIT: tr(t"bot-settings-view-build-edit-reviews = Build edit reviews"),
    VoteKind.DELETE_LOG: tr(t"bot-settings-view-deletion-votes = Deletion votes"),
    VoteKind.GENERIC: tr(t"bot-settings-view-polls = Polls"),
}


@dataclass(slots=True)
class _SettingsLocalization:
    # Keep the mounted root binding even when a later render rolls back UI values.
    root: MessageRoot | None = None
    fallback: str | None = None


class SettingsPanel(Screen):
    """Compose server and voting editors with one guild revision and edit history."""

    policy = ResponseSpec(timeout=SESSION_SECONDS, session=SessionSpec("settings", scope=ScopeKind.USER_GUILD))

    def __init__(
        self,
        *,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        guild: discord.Guild,
        grants: Grants,
        personal_settings: RouteRef,
        owner_guild_id: int | None = None,
    ) -> None:
        self._personal_settings = personal_settings
        self._guild = guild
        self._owner_guild_id = owner_guild_id
        self.settings = SettingsEditor(client, guild.id, grants, actor)
        self.edits = self.settings.edits
        self.server = ServerSettings(self.settings, guild, editable=SETTINGS_SERVER_EDIT in grants)
        self.confirmation = Confirmation(grants)
        self.voting = VotingSettings(
            self.settings,
            self.confirmation,
            guild,
            editable=SETTINGS_VOTING_EDIT in grants,
            owner_guild_id=owner_guild_id,
        )
        shows_server = SETTINGS_SERVER_VIEW in grants or SETTINGS_SERVER_EDIT in grants
        shows_voting = SETTINGS_SERVER_VIEW in grants or SETTINGS_VOTING_EDIT in grants
        self.tabs = widgets.Tabs[ComponentsV2Target, Request](
            (
                shows_server and widgets.Tab("server", tr(t"settings-tab-server = Server"), self.server),
                shows_voting and widgets.Tab("voting", tr(t"bot-settings-view-voting = Voting"), self.voting),
                shows_server
                and widgets.Tab("diagnostics", tr(t"settings-tab-diagnostics = Diagnostics"), self._diagnostics_tab),
            ),
            key="settings-navigation",
            on_change=self._tab_changed,
        )

    @property
    def grants(self) -> Grants:
        return self.settings.grants

    @override
    def render(self) -> ScreenFrame:
        return ScreenFrame(
            body=self.settings.saved.render(lambda _: self.tabs),
            interrupt=self.confirmation.pending,
            actions=(
                ui.action(
                    tr(t"personal-settings = Personal settings"),
                    self._personal_settings,
                    key="personal-settings",
                    in_place=True,
                ),
            ),
        )

    async def _tab_changed(self, event: widgets.TransitionEvent[widgets.TabsState, Request]) -> None:
        """Reload the settings each tab shows. Stay put if diagnostics are no longer allowed."""
        if event.state.selected == "diagnostics":
            if not await self.grants.confirm(event.source, SETTINGS_SERVER_VIEW, SETTINGS_SERVER_EDIT):
                self.tabs.focus(event.previous.selected)
                return
            # Permissions can change without the settings changing.
            self.diagnostics.invalidate()
        await self.settings.saved.reload()

    def _diagnostics_tab(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        return (
            self.diagnostics.render(),
            ui.action_row(
                ui.action(tr(t"settings-diagnostics-rerun = Run checks again"), self._rerun_checks, key="rerun-checks")
            ),
        )

    async def _rerun_checks(self, event: ui.PressEvent) -> None:
        if await self.grants.confirm(event, SETTINGS_SERVER_VIEW, SETTINGS_SERVER_EDIT):
            # The settings may have been changed elsewhere too.
            await self.settings.saved.reload()
            self.diagnostics.invalidate()

    @ui.resource
    async def diagnostics(self) -> GuildPermissionDiagnostics:
        settings = (await self.settings.saved).settings
        application = await self.edits.application()
        boards = (
            await application.starboards.list_for_guild(self._guild.id)
            if await self.settings.grants.allows(STARBOARD_BOARD_VIEW)
            else ()
        )
        role_id = None
        if self._guild.id == self._owner_guild_id:
            role_id = (await application.settings.get_runtime()).redstoner_role_id
        return GuildPermissionDiagnostics(self._guild, settings, boards, redstoner_role_id=role_id)


@dataclass(frozen=True, slots=True)
class SavedSettings:
    """A server's settings and the revision an edit to them must expect."""

    settings: GuildSettings
    revision: int


class SettingsEditor(ui.Reactive):
    """Load and save the settings shared by both settings pages."""

    def __init__(
        self,
        client: RedstoneSquid,
        guild_id: int,
        grants: Grants,
        actor: Callable[[], Awaitable[Actor]],
    ) -> None:
        self._guild_locales = client.guild_locales
        self._guild_id = guild_id
        self.grants = grants
        self.localization = _SettingsLocalization()
        self.edits = EditController(client, actor, self.saved.reload)

    @ui.resource
    async def saved(self) -> SavedSettings:
        self._guild_locales.invalidate(self._guild_id)
        settings, revision = await (await self.edits.application()).settings.guild_snapshot(self._guild_id)
        if self.localization.root is not None:
            self.localization.root.localize(localization_for(settings.locale or self.localization.fallback))
        return SavedSettings(settings, revision)

    @property
    def snapshot(self) -> GuildSettings:
        return self.saved.latest_value.settings

    @property
    def revision(self) -> int:
        return self.saved.latest_value.revision

    async def save(self, values: EditValues, label: ui.TextLike) -> None:
        await self.edits.bind(GUILD_EDIT, EditTarget.guild_settings(self._guild_id), self.revision).save(values, label)


class ServerSettings(ui.Component[ComponentsV2Target, Request]):
    """Edit publication channels and language from the shared guild snapshot."""

    def __init__(self, settings: SettingsEditor, guild: discord.Guild, *, editable: bool) -> None:
        self._settings = settings
        self._guild = guild
        self._editable = editable

    @property
    def grants(self) -> Grants:
        return self._settings.grants

    @property
    def locale_override(self) -> str | None:
        return self._settings.snapshot.locale

    def channel_id(self, setting: ScalarChannelSetting) -> int | None:
        return getattr(self._settings.snapshot, CHANNEL_FIELDS[setting])

    @override
    def render(self) -> Sequence[ui.LayoutNode[ComponentsV2Target, Request]]:
        description = (
            tr(
                t"bot-settings-view-change-as-many-as-you-like-an = Change as many as you like; an emptied "
                t"picker clears that setting."
            )
            if self._editable
            else None
        )
        children: list[ui.LayoutNode[ComponentsV2Target, Request]] = [
            ui.section(
                description and ui.paragraph(description).truncate(),
                ui.fields(*self._server_fields()),
                title=ui.heading(tr(t"bot-settings-view-server-settings = Server settings")),
            )
        ]
        if self._editable:
            for setting in CHANNEL_SETTINGS:
                selected = self.channel_id(setting)

                async def change(event: ui.EntityEvent, current: ScalarChannelSetting = setting) -> None:
                    await self._channel_changed(event, current)

                children.append(
                    ui.entity_picker(
                        key=f"channel-{setting}",
                        entity_type=ui.entity.EntityType.CONVERSATION,
                        selection=()
                        if selected is None
                        else (ui.entity.EntityRef(ui.entity.EntityKind.CONVERSATION, selected),),
                        on_change=change,
                        minimum=0,
                        maximum=1,
                        conversation_types=CONVERSATION_TYPES,
                        placeholder=SETTING_LABELS[setting],
                    )
                )
            children.append(
                ui.choices(
                    *(
                        ui.choice(
                            tr(t"bot-settings-view-follow-discord = Follow Discord") if tag == FOLLOW_DISCORD else tag,
                            key=tag,
                        )
                        for tag in (FOLLOW_DISCORD, *sorted(SUPPORTED_LOCALES))
                    ),
                    key="locale",
                    selection=(self.locale_override or FOLLOW_DISCORD,),
                    on_change=self._locale_changed,
                )
            )
        return children

    @requires_grant(SETTINGS_SERVER_EDIT)
    async def _channel_changed(self, event: ui.EntityEvent, setting: ScalarChannelSetting) -> None:
        channel_id = event.selected[0].id if event.selected else None
        if channel_id is not None and not isinstance(channel_id, int):
            await event.notice(tr(t"settings-channel-invalid = That channel selection is invalid."))
            return
        await self.set_channel(setting, channel_id)

    @requires_grant(SETTINGS_SERVER_EDIT)
    async def _locale_changed(self, event: ChoiceEvent) -> None:
        request = event.context
        assert request.root is not None
        await self.set_locale(
            None if event.selected[0] == FOLLOW_DISCORD else event.selected[0],
            message_root=request.root,
        )

    async def set_channel(self, setting: ScalarChannelSetting, channel_id: int | None) -> None:
        setting_label = SETTING_LABELS[setting]
        await self._settings.save(
            EditValues.of({CHANNEL_FIELDS[setting]: channel_id}),
            md_tr(t"bot-settings-view-changed = Changed {setting_label}"),
        )

    async def set_locale(self, locale: str | None, *, message_root: MessageRoot) -> None:
        if self._settings.localization.root is None:
            self._settings.localization.fallback = message_root.localization.locale
        self._settings.localization.root = message_root
        await self._settings.save(
            EditValues.of({"locale": locale}),
            tr(t"bot-settings-view-changed-the-bot-language = Changed the bot language"),
        )

    def _server_fields(self) -> list[ui.semantic.Field]:
        fields = [
            ui.field(SETTING_LABELS[setting], self._channel_display(self.channel_id(setting)))
            for setting in CHANNEL_SETTINGS
        ]
        language = (
            self.locale_override
            if self.locale_override is not None
            else tr(t"settings-follow-server-language = Following this server's Discord language")
        )
        fields.append(ui.field(tr(t"bot-settings-view-bot-language = Bot language"), language))
        return fields

    def _channel_display(self, channel_id: int | None) -> ui.TextLike:
        if channel_id is None:
            return md_tr(t"bot-settings-view-not-set = _Not set_")
        if self._guild.get_channel_or_thread(channel_id) is None:
            return md_tr(
                t"bot-settings-view-not-found = _Not found_ ({channel_id!s})",
            )
        return ui.mention(channel_id, kind="channel")


class VotingSettings(ui.Component[ComponentsV2Target, Request]):
    """Own voting kind selection and configuration forms."""

    kind: VoteKind = ui.state(VoteKind.BUILD)

    def __init__(
        self,
        settings: SettingsEditor,
        confirmation: Confirmation,
        guild: discord.Guild,
        *,
        editable: bool,
        owner_guild_id: int | None,
    ) -> None:
        self._settings = settings
        self._confirmation = confirmation
        self._guild = guild
        self._editable = editable
        self._owner_guild_id = owner_guild_id

    @property
    def grants(self) -> Grants:
        return self._settings.grants

    @property
    def configuration(self) -> VoteConfiguration:
        return self._settings.snapshot.voting[self.kind]

    @override
    def render(self) -> Sequence[ui.LayoutNode[ComponentsV2Target, Request]]:
        scope_note = self._scope_note()
        kind_label = KIND_LABELS[self.kind]
        children: list[ui.LayoutNode[ComponentsV2Target, Request]] = [
            ui.section(
                ui.fields(*self._voting_fields()),
                scope_note and ui.note(scope_note),
                title=ui.heading(md_tr(t"bot-settings-view-voting-2 = Voting — {kind_label}")),
            ),
            *self._role_multipliers(),
            ui.choices(
                *(ui.choice(label, key=kind.value) for kind, label in KIND_LABELS.items()),
                key="vote-kind",
                selection=(self.kind.value,),
                on_change=self._kind_changed,
            ),
        ]
        if self._editable:
            children.append(
                ui.entity_picker(
                    key="role-weight",
                    entity_type=ui.entity.EntityType.ROLE,
                    on_change=self._role_changed,
                    minimum=1,
                    maximum=1,
                    placeholder=tr(t"bot-settings-view-choose-a-role = Choose a role"),
                )
            )
        actions: list[ui.semantic.Action] = []
        if self._editable:
            actions.extend(
                (
                    ui.action(
                        tr(t"bot-settings-view-edit-emojis = Edit emojis"),
                        self._edit_emojis,
                        key="edit-emojis",
                        emphasis=ui.semantic.Emphasis.STRONG,
                    ),
                    ui.action(tr(t"bot-settings-view-reset = Reset"), self._reset, key="reset"),
                )
            )
        children.append(ui.actions(*actions, key="voting-actions", overflow="menu"))
        return children

    def weight_for(self, role_id: int) -> float | None:
        return next((weight.multiplier for weight in self.configuration.weights if weight.role_id == role_id), None)

    @requires_grant(SETTINGS_VOTING_EDIT)
    async def _role_changed(self, event: ui.EntityEvent) -> None:
        role_id = event.selected[0].id
        if not isinstance(role_id, int):
            await event.notice(
                tr(t"bot-settings-view-that-role-selection-is-invalid = That role selection is invalid.")
            )
            return
        role = self._guild.get_role(role_id)
        if role is None:
            await event.notice(tr(t"bot-settings-view-that-role-has-been-deleted = That role has been deleted."))
            return
        role_name = role.name
        await event.present_form(
            replace(
                _VoteWeightForm(
                    multiplier=f"{current:g}" if (current := self.weight_for(role.id)) is not None else "",
                ).spec(),
                title=md_tr(t"bot-settings-view-vote-weight-for = Vote weight for {role_name}"),
            ),
            key="role-weight",
            on_submit=lambda form_event: self._role_weight_submitted(form_event, role.id),
        )

    @requires_grant(SETTINGS_VOTING_EDIT)
    async def _edit_emojis(self, event: ui.PressEvent) -> None:
        snapshot = self._settings.snapshot
        revision, kind = self._settings.revision, self.kind
        before = snapshot.voting[kind]
        menu = (
            before.preset.menu
            if before.preset is not None
            else (
                replace(
                    DEFAULT_VOTE_MENU,
                    aliases=tuple(replace(alias, guild_id=self._guild.id) for alias in DEFAULT_VOTE_MENU.aliases),
                )
                if kind is not VoteKind.GENERIC
                else None
            )
        )
        source = cast(PressEvent, event)
        assert source.context.root is not None
        parent = source.context.root.component
        assert isinstance(parent, Screen)

        async def selected(result: ScreenResultEvent[VoteMenu]) -> None:
            if not await self.grants.confirm(result, SETTINGS_VOTING_EDIT):
                return
            after = replace(before, preset=EmojiPreset(self._guild.id, kind, result.value))
            values = snapshot.model_copy(update={"voting": snapshot.voting | {kind: after}})
            await self._settings.edits.bind(GUILD_EDIT, EditTarget.guild_settings(self._guild.id), revision).save(
                EditValues.of({"voting": values.model_dump(mode="json")["voting"]}), KIND_LABELS[kind]
            )

        await parent.open_child(source, VoteEmojiEditor(self._guild, kind, menu), on_result=selected)

    @requires_grant(SETTINGS_VOTING_EDIT)
    async def _role_weight_submitted(self, event: ui.SubmitEvent, role_id: int) -> None:
        form = _VoteWeightForm.from_submission(event)
        text = (form.multiplier or "").strip()
        try:
            await self.set_weight(role_id, float(text) if text else None)
        except InvalidVoteConfigurationError, ValueError:
            await event.notice(
                tr(t"settings-vote-multiplier-invalid = A vote multiplier must be a positive number, such as 1.5.")
            )

    @requires_grant(SETTINGS_VOTING_EDIT)
    async def _reset(self, event: ui.PressEvent) -> None:
        kind = self.kind
        kind_label = KIND_LABELS[kind]

        async def confirmed(_event: ui.ActionEvent[Any]) -> None:
            await self._save_voting(kind, VoteConfiguration(None, ()))

        self._confirmation.ask(
            tr(t"settings-voting-reset-title = Reset voting"),
            md_tr(t"settings-voting-reset-question = Remove the emojis and role multipliers set for **{kind_label}**?"),
            confirm=tr(t"bot-settings-view-reset = Reset"),
            on_confirm=confirmed,
            requires=(SETTINGS_VOTING_EDIT,),
            key="reset-voting",
        )

    async def set_weight(self, role_id: int, multiplier: float | None) -> None:
        before = self.configuration
        weights = tuple(weight for weight in before.weights if weight.role_id != role_id)
        if multiplier is not None:
            weights += (RoleWeight(self._guild.id, self.kind, role_id, multiplier),)
        await self._save_voting(
            self.kind, replace(before, weights=tuple(sorted(weights, key=lambda weight: weight.role_id)))
        )

    async def _save_voting(self, kind: VoteKind, after: VoteConfiguration) -> None:
        snapshot = self._settings.snapshot
        value = snapshot.model_copy(update={"voting": snapshot.voting | {kind: after}})
        await self._settings.save(EditValues.of({"voting": value.model_dump(mode="json")["voting"]}), KIND_LABELS[kind])

    def _voting_fields(self) -> list[ui.semantic.Field]:
        preset = self.configuration.preset
        emojis = (
            Text.join(
                "\n",
                (
                    Text(t"{emoji_text(alias.emoji)} — {option.label or option.choice.value}")
                    for option, alias in preset.menu.rows()
                ),
            )
            if preset is not None and preset.menu.aliases
            else md_tr(t"bot-settings-view-none = _None_")
        )
        return [ui.field(tr(t"bot-settings-view-emojis = Emojis"), emojis)]

    def _role_multipliers(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        title = tr(t"bot-settings-view-role-multipliers = Role multipliers")
        rows: list[ui.LayoutNode[ComponentsV2Target, Request]] = []
        for weight in self.configuration.weights:
            role = self._role_display(weight.role_id)
            multiplier = weight.multiplier
            rows.append(
                ui.paragraph(
                    md_tr(
                        t"bot-settings-role-multiplier = {role} — "
                        t"{NUMBER(multiplier, use_grouping=False, maximum_significant_digits=6)}x",
                    )
                )
            )
        if not rows:
            return (ui.fields(ui.field(title, md_tr(t"bot-settings-view-none = _None_"))),)
        return (
            ui.heading(title, level=3).keep_with_next(),
            ui.paginated(*rows, key="role-multipliers", title="", page_size=10),
        )

    def _role_display(self, role_id: int) -> ui.TextLike:
        role = self._guild.get_role(role_id)
        if role is None:
            return md_tr(
                t"bot-settings-view-deleted-role = _Deleted role_ ({role_id!s})",
            )
        return role.name

    def _scope_note(self) -> ui.TextLike | None:
        if self.kind is VoteKind.GENERIC:
            return tr(t"settings-poll-weighting-explained = Defaults for new polls. Authors can change them per poll.")
        if self.kind not in {VoteKind.BUILD, VoteKind.BUILD_EDIT} or self._owner_guild_id in (None, self._guild.id):
            return None
        return tr(
            t"settings-review-weighting-explained = Build reviews are weighted by "
            t"the network's own server, so these multipliers do not apply here."
        )

    async def _kind_changed(self, event: ui.ChoiceEvent) -> None:
        self.kind = VoteKind(event.selected[0])
        await self._settings.saved.reload()


class _VoteWeightForm(ui.forms.Form[Request[Any, Any]]):
    multiplier = ui.forms.TextField(
        label=tr(t"settings-role-multiplier-help = Multiplier; leave empty to remove this role's weight"),
        placeholder="1.5",
        required=False,
        maximum=16,
    )
