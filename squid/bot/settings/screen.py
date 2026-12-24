"""Interactive Components V2 rendering for server settings."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, cast, override

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.chrome import CHROME
from squid.bot.diagnostics.permissions import GuildPermissionDiagnostics
from squid.bot.edit_controller import EditController
from squid.bot.frame import ScreenFrame
from squid.bot.i18n import localization_for
from squid.bot.settings.vote_emoji_editor import VoteEmojiEditor
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import Actor
from squid.core.edits.domain import EditValues
from squid.core.i18n import SUPPORTED_LOCALES
from squid.core.permissions.domain.catalogue import (
    SETTINGS_SERVER_EDIT,
    SETTINGS_SERVER_VIEW,
    SETTINGS_VOTING_EDIT,
    STARBOARD_BOARD_VIEW,
)
from squid.core.settings.application.edits import GUILD_EDIT, guild_target
from squid.core.settings.domain import ScalarChannelSetting
from squid.core.settings.domain.guild import CHANNEL_FIELDS, GuildSettings
from squid.core.voting.domain import (
    DEFAULT_VOTE_MENU,
    EmojiPreset,
    RoleWeight,
    VoteAlias,
    VoteChoice,
    VoteKind,
    VoteMenu,
    VoteOption,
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
    diagnostics: ui.ErrorBoundary[ComponentsV2Target, Request] | None = ui.state(None, opaque=True)
    tabs: widgets.Tabs[ComponentsV2Target, Request] | None = ui.state(None, opaque=True)

    def __init__(
        self,
        *,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        guild: discord.Guild,
        grants: Grants,
        personal_settings_id: str,
        owner_guild_id: int | None = None,
    ) -> None:
        self._personal_settings_id = personal_settings_id
        self._guild = guild
        self._owner_guild_id = owner_guild_id
        self.settings = SettingsEditor(client, guild.id, grants, actor)
        self.edits = self.settings.edits
        self.server = ServerSettings(self.settings, guild, editable=SETTINGS_SERVER_EDIT in grants)
        self.voting = VotingSettings(
            self.settings, guild, editable=SETTINGS_VOTING_EDIT in grants, owner_guild_id=owner_guild_id
        )
        self._build_tabs()

    @property
    def grants(self) -> Grants:
        return self.settings.grants

    @override
    async def on_load(self) -> None:
        await self.settings.refresh()

    def _build_tabs(self) -> None:
        """Place the tabs the viewer may see, keeping the selected one."""
        grants = self.settings.grants
        shows_server = SETTINGS_SERVER_VIEW in grants or SETTINGS_SERVER_EDIT in grants
        shows_voting = SETTINGS_SERVER_VIEW in grants or SETTINGS_VOTING_EDIT in grants
        tabs: list[widgets.Tab[ComponentsV2Target, Request]] = []
        if shows_server:
            tabs.append(widgets.Tab("server", tr(t"settings-tab-server = Server"), self.server))
        if shows_voting:
            tabs.append(widgets.Tab("voting", tr(t"bot-settings-view-voting = Voting"), self.voting))
        if shows_server:
            diagnostics = self.diagnostics or ui.status(CHROME.loading)
            tabs.append(widgets.Tab("diagnostics", tr(t"settings-tab-diagnostics = Diagnostics"), diagnostics))
        self.tabs = widgets.Tabs(
            tabs,
            key="settings-navigation",
            initial_state=None if self.tabs is None else self.tabs.machine_state,
            on_change=self._tab_changed,
        )

    @override
    def render(self) -> ScreenFrame:
        return ScreenFrame(
            body=self.tabs,
            edits=self.edits,
            actions=(
                ui.routed_action(
                    tr(t"personal-settings = Personal settings"), self._personal_settings_id, key="personal-settings"
                ),
            ),
        )

    async def _tab_changed(self, event: widgets.TransitionEvent[widgets.TabsState, Request]) -> None:
        """Reload the settings each tab shows. Stay put if diagnostics are no longer allowed."""
        match event.state.selected:
            case "voting":
                self.voting.confirming_reset = False
                await self.settings.refresh()
            case "diagnostics":
                if not await self.grants.confirm(event.source, SETTINGS_SERVER_VIEW, SETTINGS_SERVER_EDIT):
                    assert self.tabs is not None
                    self.tabs.focus(event.previous.selected)
                    return
                await self.settings.refresh()
                # A fresh Suspense on each visit, so the tab shows current diagnostics.
                self.diagnostics = ui.ErrorBoundary(
                    ui.Suspense.load(self._load_diagnostics, ui.status(CHROME.loading)), self._diagnostics_failed
                )
                self._build_tabs()
            case _:
                await self.settings.refresh()

    async def _load_diagnostics(self) -> GuildPermissionDiagnostics:
        snapshot = self.settings.snapshot
        assert snapshot is not None
        application = await self.edits.application()
        boards = (
            await application.starboards.list_for_guild(self._guild.id)
            if await self.settings.grants.allows(STARBOARD_BOARD_VIEW)
            else ()
        )
        role_id = None
        if self._guild.id == self._owner_guild_id:
            role_id = (await application.settings.get_runtime()).redstoner_role_id
        return GuildPermissionDiagnostics(self._guild, snapshot, boards, redstoner_role_id=role_id)

    @staticmethod
    def _diagnostics_failed(boundary: ui.ErrorBoundary[ComponentsV2Target, Request]) -> ui.LayoutNode:
        return ui.stack(
            ui.status(CHROME.load_failed, tone=ui.Tone.DANGER),
            ui.actions(
                ui.action(CHROME.retry, boundary.retry, key="diagnostics-retry"),
                key="diagnostics-retry-actions",
                overflow="menu",
            ),
        )


class SettingsEditor(ui.Reactive):
    """Own the guild snapshot and revision shared by both settings pages."""

    snapshot: GuildSettings | None = ui.state(None)
    revision: int = ui.state(0)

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
        self.edits = EditController(client, actor, self.refresh)

    async def refresh(self) -> None:
        self._guild_locales.invalidate(self._guild_id)
        self.snapshot, self.revision = await (await self.edits.application()).settings.guild_snapshot(self._guild_id)
        if self.localization.root is not None:
            self.localization.root.localize(localization_for(self.snapshot.locale or self.localization.fallback))

    async def save(self, values: EditValues, label: ui.TextLike) -> None:
        if self.snapshot is None:
            await self.refresh()
        await self.edits.bind(GUILD_EDIT, guild_target(self._guild_id), self.revision).save(values, label)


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
        return None if self._settings.snapshot is None else self._settings.snapshot.locale

    def channel_id(self, setting: ScalarChannelSetting) -> int | None:
        snapshot = self._settings.snapshot
        return None if snapshot is None else getattr(snapshot, CHANNEL_FIELDS[setting])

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
    """Own voting kind selection, configuration forms, and reset confirmation."""

    kind: VoteKind = ui.state(VoteKind.BUILD)
    confirming_reset: bool = ui.state(False)

    def __init__(
        self,
        settings: SettingsEditor,
        guild: discord.Guild,
        *,
        editable: bool,
        owner_guild_id: int | None,
    ) -> None:
        self._settings = settings
        self._guild = guild
        self._editable = editable
        self._owner_guild_id = owner_guild_id

    @property
    def grants(self) -> Grants:
        return self._settings.grants

    @property
    def configuration(self) -> VoteConfiguration:
        snapshot = self._settings.snapshot
        return VoteConfiguration(None, ()) if snapshot is None else snapshot.voting[self.kind]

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
                    ui.action(
                        tr(t"bot-settings-view-confirm-reset = Confirm reset")
                        if self.confirming_reset
                        else tr(t"bot-settings-view-reset = Reset"),
                        self._reset,
                        key="reset",
                        tone=ui.Tone.DANGER if self.confirming_reset else ui.Tone.NEUTRAL,
                    ),
                )
            )
        children.append(ui.actions(*actions, key="voting-actions", overflow="menu"))
        return children

    def emoji_preset_text(self) -> str:
        return (
            "\n".join(
                f"{option.choice.value} | {alias.emoji}" for option, alias in self.configuration.preset.menu.rows()
            )
            if self.configuration.preset
            else ""
        )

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
        assert snapshot is not None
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
            await self._settings.edits.bind(GUILD_EDIT, guild_target(self._guild.id), revision).save(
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
    async def _emoji_form_submitted(self, event: ui.SubmitEvent) -> None:
        form = _VoteEmojisForm.from_submission(event)
        text = form.aliases
        rows: list[tuple[VoteOption, VoteAlias]] = []
        for position, line in enumerate(filter(None, (line.strip() for line in text.splitlines()))):
            parts = [part.strip() for part in line.split("|", 1)]
            if len(parts) != 2:
                await event.notice(md_tr(t"settings-emoji-format-error = Each line must read `choice | emoji`."))
                return
            choice_text, emoji = parts
            try:
                choice = VoteChoice.GENERIC if self.kind is VoteKind.GENERIC else VoteChoice(choice_text)
            except ValueError:
                await event.notice(
                    md_tr(
                        t"bot-settings-view-is-not-a-vote-choice = `{choice_text}` is not a vote choice.",
                    )
                )
                return
            parsed = discord.PartialEmoji.from_str(emoji)
            if parsed.is_custom_emoji():
                custom = self._guild.get_emoji(parsed.id or 0)
                if custom is None or not custom.is_usable():
                    await event.notice(
                        md_tr(
                            t"settings-custom-emoji-unavailable = The custom emoji {emoji} is inaccessible.",
                        )
                    )
                    return
            generic = self.kind is VoteKind.GENERIC
            option_id = str(position + 1) if generic else choice.value
            rows.append(
                (
                    VoteOption(option_id, choice, label=f"Option {position + 1}" if generic else None),
                    VoteAlias(option_id, emoji, self._guild.id),
                )
            )
        try:
            await self.set_emojis(VoteMenu.of(rows))
        except InvalidVoteConfigurationError as error:
            await event.notice(str(error))

    @requires_grant(SETTINGS_VOTING_EDIT)
    async def _reset(self, event: ui.PressEvent) -> None:
        if self.confirming_reset:
            await self.reset_voting()
        else:
            self.arm_reset()

    async def set_weight(self, role_id: int, multiplier: float | None) -> None:
        if self._settings.snapshot is None:
            await self._settings.refresh()
        assert self._settings.snapshot is not None
        before = self._settings.snapshot.voting[self.kind]
        weights = tuple(weight for weight in before.weights if weight.role_id != role_id)
        if multiplier is not None:
            weights += (RoleWeight(self._guild.id, self.kind, role_id, multiplier),)
        await self._save_voting(replace(before, weights=tuple(sorted(weights, key=lambda weight: weight.role_id))))

    async def set_emojis(self, menu: VoteMenu) -> None:
        if self._settings.snapshot is None:
            await self._settings.refresh()
        assert self._settings.snapshot is not None
        before = self._settings.snapshot.voting[self.kind]
        await self._save_voting(
            replace(before, preset=EmojiPreset(self._guild.id, self.kind, menu.validated(self.kind)))
        )

    async def _save_voting(self, after: VoteConfiguration) -> None:
        assert self._settings.snapshot is not None
        value = self._settings.snapshot.model_copy(
            update={"voting": self._settings.snapshot.voting | {self.kind: after}}
        )
        await self._settings.save(
            EditValues.of({"voting": value.model_dump(mode="json")["voting"]}), KIND_LABELS[self.kind]
        )
        self.confirming_reset = False

    def arm_reset(self) -> None:
        self.confirming_reset = True

    async def reset_voting(self) -> None:
        await self._save_voting(VoteConfiguration(None, ()))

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
        weight_lines: list[Text] = []
        for weight in self.configuration.weights:
            role = self._role_display(weight.role_id)
            multiplier = weight.multiplier
            weight_lines.append(
                md_tr(
                    t"bot-settings-role-multiplier = {role} — "
                    t"{NUMBER(multiplier, use_grouping=False, maximum_significant_digits=6)}x",
                )
            )
        weights = ui.text.Text.join("\n", weight_lines) if weight_lines else md_tr(t"bot-settings-view-none = _None_")
        return [
            ui.field(tr(t"bot-settings-view-emojis = Emojis"), emojis),
            ui.field(tr(t"bot-settings-view-role-multipliers = Role multipliers"), weights),
        ]

    def _role_display(self, role_id: int) -> ui.TextLike:
        role = self._guild.get_role(role_id)
        if role is None:
            return md_tr(
                t"bot-settings-view-deleted-role = _Deleted role_ ({role_id!s})",
            )
        return role.name

    def _scope_note(self) -> ui.TextLike | None:
        if self.kind not in {VoteKind.BUILD, VoteKind.BUILD_EDIT} or self._owner_guild_id in (None, self._guild.id):
            return None
        return tr(
            t"settings-review-weighting-explained = Build reviews are weighted by "
            t"the network's own server, so these multipliers do not apply here."
        )

    async def _kind_changed(self, event: ui.ChoiceEvent) -> None:
        self.kind = VoteKind(event.selected[0])
        await self._settings.refresh()
        self.confirming_reset = False


class _VoteWeightForm(ui.forms.Form[Request[Any, Any]]):
    multiplier = ui.forms.TextField(
        label=tr(t"settings-role-multiplier-help = Multiplier; leave empty to remove this role's weight"),
        placeholder="1.5",
        required=False,
        maximum=16,
    )


class _VoteEmojisForm(ui.forms.Form[Request[Any, Any]]):
    aliases = ui.forms.TextAreaField(
        label=md_tr(t"bot-settings-view-one-choice-emoji-per-line = One `choice | emoji` per line"),
        placeholder="approve | ✅\ndeny | ❌",
        minimum=1,
        maximum=1000,
    )
