"""Canonical starboard configuration workspace."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, cast, override

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import Actor
from squid.core.edits.domain import EditValues
from squid.core.permissions.domain.catalogue import (
    STARBOARD_BOARD_CREATE,
    STARBOARD_BOARD_DELETE,
    STARBOARD_BOARD_EDIT,
    STARBOARD_EMOJI_EDIT,
    STARBOARD_WEIGHT_EDIT,
)
from squid.core.starboard.application.edits import (
    STARBOARD_CREATE,
    STARBOARD_DELETE,
    STARBOARD_EDIT,
    BoardPresence,
    BoardValues,
    starboard_target,
)
from squid.core.starboard.application.snapshots import StarboardSnapshot
from squid.core.starboard.domain import EDITABLE_SETTINGS, StarboardDirection
from squid.core.starboard.models import StarboardConfig, StarboardEmoji
from squid_i18n import Text, emoji_text, md_tr, mention
from squid_ui.ext.discord import Request, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.form_fields import EntityField
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

type ChannelValidator = Callable[[int], Awaitable[None]]


class StarboardScreen(Screen):
    """A guild configuration session that rechecks permission before each mutation.

    Grants held at open choose visible controls; each action, including deletion
    confirmation, rechecks them before it runs.
    """

    _snapshots: Mapping[int, StarboardSnapshot] = ui.state({})
    _browser: widgets.Browser[StarboardConfig, ComponentsV2Target, Request] | None = ui.state(default=None)
    _tabs: widgets.ComponentDriver[widgets.TabsState, ComponentsV2Target, Request] | None = ui.state(default=None)

    policy = ResponseSpec(timeout=300, session=SessionSpec("starboard", scope=ScopeKind.USER_GUILD))

    def __init__(
        self,
        client: RedstoneSquid,
        *,
        guild_id: int,
        grants: Grants,
        actor: Callable[[], Awaitable[Actor]],
        validate_channel: ChannelValidator,
        role_label: Callable[[int], ui.TextLike] | None = None,
    ) -> None:
        self._guild_id = guild_id
        self.grants = grants
        self._validate_channel = validate_channel
        self.role_label = role_label or (lambda _id: tr(t"starboard-unknown-role = Deleted role"))
        self.edits = EditController(client, actor, self._refresh)
        self.confirmation = Confirmation(grants)
        self.navigation = widgets.Navigation()
        # Kept for the session, so a board keeps its subtab and open entries across saves.
        self._editors: dict[int, _BoardEditor] = {}

    @override
    async def on_load(self) -> None:
        await self._refresh()

    def snapshot(self, board_id: int) -> StarboardSnapshot | None:
        return self._snapshots.get(board_id)

    async def _refresh(self) -> None:
        starboards = (await self.edits.application()).starboards
        snapshots = {}
        for board in await starboards.list_for_guild(self._guild_id):
            snapshot = await starboards.snapshot(board.id)
            if snapshot is not None:
                snapshots[snapshot.id] = snapshot
        self._snapshots = snapshots
        source = ui.sources.ListSource(tuple(snapshot.config() for snapshot in snapshots.values()))
        if self._browser is not None:
            self._browser.session.update(source)
            for editor in self._editors.values():
                await editor.reload()
            return
        self._browser = widgets.Browser(
            source,
            key="boards",
            identity=lambda board: str(board.id),
            label=lambda board: board.name,
            summary=lambda board: Text(
                t"{board.name} · {mention(board.channel_id, kind='channel')} · {board.required:g} votes"
            ),
            detail=self._board_editor,
            pagination=ui.pages.auto(size=10),
            title=tr(t"bot-starboard-screen-starboards = Starboards"),
            empty=tr(t"starboard-none-configured = No starboards are configured."),
        )
        tabs = [widgets.Tab("boards", tr(t"bot-starboard-screen-boards = Boards"), self._browser)]
        if STARBOARD_BOARD_CREATE in self.grants:
            tabs.append(widgets.Tab("create", tr(t"bot-starboard-screen-create = Create"), self._create_nodes()))
        self._tabs = widgets.Tabs(tabs, key="starboard-tabs")

    @override
    def render(self) -> ScreenFrame:
        ui.provide(widgets.navigation.current, self.navigation)
        return ScreenFrame(
            title=tr(t"bot-starboard-screen-starboard-configuration = Starboard configuration"),
            body=self._tabs,
            interrupt=self.confirmation.pending,
            edits=self.edits,
        )

    def _create_nodes(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        return (
            ui.section(
                ui.paragraph(
                    tr(
                        t"starboard-create-help = Create a starboard, then choose which reactions count and where "
                        t"highlighted messages appear."
                    )
                ),
                title=ui.heading(tr(t"starboard-create-heading = Highlight community favourites")),
            ),
            ui.form_trigger(
                tr(t"bot-starboard-screen-create-starboard = Create starboard"),
                _CreateBoardForm().spec(),
                key="create-board",
                on_submit=self._create,
            ),
        )

    def _board_editor(self, board: StarboardConfig) -> _BoardEditor:
        if (editor := self._editors.get(board.id)) is None:
            editor = self._editors[board.id] = _BoardEditor(self, board.id)
        return editor

    @requires_grant(STARBOARD_BOARD_EDIT)
    async def _choose_setting(self, snapshot: StarboardSnapshot, event: ui.ChoiceEvent) -> None:
        setting = event.selected[0]
        await event.present_form(
            _setting_form(setting, dict(snapshot.settings)[setting]),
            key="edit-setting",
            on_submit=partial(self._edit, snapshot, setting),
        )

    @requires_grant(STARBOARD_BOARD_CREATE)
    async def _create[ContextT](self, event: ui.SubmitEvent[ContextT]) -> None:
        form = _CreateBoardForm.from_submission(event)
        channel_id = cast(discord.abc.Snowflake, form.channel_id).id
        name = form.name
        required = form.required
        await self._validate_channel(channel_id)
        identity = await (await self.edits.application()).starboards.reserve_id()
        created = StarboardConfig(
            id=identity,
            guild_id=self._guild_id,
            channel_id=channel_id,
            name=name,
            required=required,
            emojis=(
                StarboardEmoji(emoji="⭐", direction="up", position=0),
                StarboardEmoji(emoji="💩", direction="down", position=1),
            ),
        )
        values = BoardPresence(**BoardValues.capture(StarboardSnapshot.capture(created, {})).model_dump(), present=True)
        await self.edits.bind(STARBOARD_CREATE, starboard_target(identity), 0).save(
            values.values(), tr(t"starboard-history-create = Create starboard")
        )
        created_name = created.name
        await event.notice(md_tr(t"bot-starboard-screen-created-starboard = Created starboard **{created_name}**."))

    @requires_grant(STARBOARD_BOARD_EDIT)
    async def _edit[ContextT](self, before: StarboardSnapshot, setting: str, event: ui.SubmitEvent[ContextT]) -> None:
        value = event.values["value"]
        if setting == "channel_id":
            value = cast(discord.abc.Snowflake, value).id
            await self._validate_channel(value)
        after = replace(before, settings=tuple((key, value if key == setting else old) for key, old in before.settings))
        await self._save(before, after)

    async def _save(self, before: StarboardSnapshot, after: StarboardSnapshot) -> None:
        await self.edits.bind(STARBOARD_EDIT, starboard_target(before.id), before.revision).save(
            BoardValues.capture(after).values(), tr(t"starboard-history-edit = Edit starboard")
        )

    @requires_grant(STARBOARD_EMOJI_EDIT)
    async def _edit_emoji[ContextT](self, before: StarboardSnapshot, event: ui.SubmitEvent[ContextT]) -> None:
        form = _EditEmojiForm.from_submission(event)
        aliases = tuple(item for item in before.aliases() if item.emoji != form.emoji)
        aliases += (
            StarboardEmoji(
                emoji=form.emoji, direction=form.direction, multiplier=form.multiplier, position=len(aliases)
            ),
        )
        await self._save(
            before,
            replace(
                before, emojis=tuple((item.emoji, item.direction, item.multiplier, item.position) for item in aliases)
            ),
        )

    @requires_grant(STARBOARD_EMOJI_EDIT)
    async def _remove_emoji(self, before: StarboardSnapshot, emoji: str, event: ui.ActionEvent[Any]) -> None:
        await self._save(before, replace(before, emojis=tuple(item for item in before.emojis if item[0] != emoji)))

    @requires_grant(STARBOARD_WEIGHT_EDIT)
    async def _edit_weight[ContextT](self, before: StarboardSnapshot, event: ui.SubmitEvent[ContextT]) -> None:
        form = _EditWeightForm.from_submission(event)
        role_id = cast(discord.abc.Snowflake, form.role_id).id
        weights = dict(before.weights)
        weights[role_id] = form.multiplier
        await self._save(before, replace(before, weights=tuple(sorted(weights.items()))))

    @requires_grant(STARBOARD_WEIGHT_EDIT)
    async def _remove_weight(self, before: StarboardSnapshot, role_id: int, event: ui.ActionEvent[Any]) -> None:
        await self._save(before, replace(before, weights=tuple(item for item in before.weights if item[0] != role_id)))

    @requires_grant(STARBOARD_BOARD_DELETE)
    async def _request_delete(self, snapshot: StarboardSnapshot, event: ui.ActionEvent[Any]) -> None:
        board_name = snapshot.config().name
        delete = self.edits.bind(STARBOARD_DELETE, starboard_target(snapshot.id), snapshot.revision)
        title = tr(t"bot-starboard-screen-delete-starboard = Delete starboard")

        async def confirmed(event: ui.ActionEvent[Any]) -> None:
            await delete.save(EditValues.of({}), title)
            await event.notice(tr(t"bot-starboard-screen-starboard-deleted = Starboard deleted."))

        self.confirmation.ask(
            title,
            md_tr(t"starboard-delete-confirmation = Delete **{board_name}** and stop mirroring new entries?"),
            confirm=tr(t"bot-starboard-screen-delete = Delete"),
            on_confirm=confirmed,
            note=tr(t"starboard-delete-audit-retention = Deleting a starboard cannot be undone from this session."),
            requires=(STARBOARD_BOARD_DELETE,),
            key="delete-starboard",
        )


class _BoardEditor(ui.Component[ComponentsV2Target, Request]):
    """One board's settings, emojis and role weights, drawn from the screen's latest snapshot."""

    def __init__(self, screen: StarboardScreen, board_id: int) -> None:
        self._screen = screen
        self._board_id = board_id
        snapshot = screen.snapshot(board_id)
        assert snapshot is not None
        self._emojis = widgets.Browser(
            ui.sources.ListSource(snapshot.aliases()),
            key="emojis",
            identity=lambda item: item.emoji,
            label=lambda item: item.emoji,
            detail=self._emoji_detail,
        )
        self._weights = widgets.Browser(
            ui.sources.ListSource(snapshot.weights),
            key="weights",
            identity=lambda item: str(item[0]),
            label=lambda item: screen.role_label(item[0]),
            detail=self._weight_detail,
        )
        grants = screen.grants
        sections: list[widgets.Tab[ComponentsV2Target, Request]] = []
        if STARBOARD_BOARD_EDIT in grants:
            sections.append(widgets.Tab("settings", tr(t"bot-starboard-screen-settings = Settings"), self._settings))
        if STARBOARD_EMOJI_EDIT in grants:
            sections.append(widgets.Tab("emojis", tr(t"bot-starboard-screen-emojis = Emojis"), self._emoji_section))
        if STARBOARD_WEIGHT_EDIT in grants:
            sections.append(
                widgets.Tab("weights", tr(t"bot-starboard-screen-role-weights = Role weights"), self._weight_section)
            )
        self._sections = widgets.Tabs(sections, key="board-editor") if sections else None

    async def reload(self) -> None:
        if (snapshot := self._screen.snapshot(self._board_id)) is None:
            return
        self._emojis.session.update(ui.sources.ListSource(snapshot.aliases()))
        self._weights.session.update(ui.sources.ListSource(snapshot.weights))

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        snapshot = self._screen.snapshot(self._board_id)
        if snapshot is None:
            return (ui.note(tr(t"starboard-deleted = This starboard has been deleted.")),)
        return (
            _board_detail(snapshot.config()),
            self._sections or ui.note(tr(t"starboard-read-only = Read only")),
            STARBOARD_BOARD_DELETE in self._screen.grants
            and ui.actions(
                ui.action(
                    tr(t"bot-starboard-screen-delete-board = Delete board"),
                    partial(self._screen._request_delete, snapshot),
                    key="delete-board",
                    tone=ui.Tone.DANGER,
                ),
                key="board-actions",
                overflow="menu",
            ),
        )

    def _current(self) -> StarboardSnapshot:
        snapshot = self._screen.snapshot(self._board_id)
        assert snapshot is not None
        return snapshot

    def _settings(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        snapshot = self._current()
        return ui.choices(
            *(
                ui.choice(
                    key.replace("_", " ").title(),
                    key=key,
                    description=f"#{value:06X}" if key == "colour" else str(value),
                )
                for key, value in snapshot.settings
            ),
            key="setting",
            on_change=partial(self._screen._choose_setting, snapshot),
        )

    def _emoji_section(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        return (
            ui.form_trigger(
                tr(t"starboard-add-emoji = Add or replace emoji"),
                _EditEmojiForm().spec(),
                key="edit-emoji",
                on_submit=partial(self._screen._edit_emoji, self._current()),
            ),
            self._emojis,
        )

    def _emoji_detail(self, item: StarboardEmoji) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return ui.actions(
            ui.action(
                tr(t"starboard-remove-emoji = Remove emoji"),
                partial(self._screen._remove_emoji, self._current(), item.emoji),
                key="remove-emoji",
                tone=ui.Tone.DANGER,
            ),
            key="emoji-actions",
            overflow="menu",
        )

    def _weight_section(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        return (
            ui.form_trigger(
                tr(t"bot-starboard-screen-edit-role-weight = Edit role weight"),
                _EditWeightForm().spec(),
                key="edit-weight",
                on_submit=partial(self._screen._edit_weight, self._current()),
            ),
            self._weights,
        )

    def _weight_detail(self, item: tuple[int, float]) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return ui.stack(
            ui.paragraph(Text(t"{mention(item[0], kind='role')} · {item[1]:g}x")),
            ui.actions(
                ui.action(
                    tr(t"starboard-remove-weight = Remove weight"),
                    partial(self._screen._remove_weight, self._current(), item[0]),
                    key="remove-weight",
                    tone=ui.Tone.DANGER,
                ),
                key="weight-actions",
                overflow="menu",
            ),
        )


def _board_detail(board: StarboardConfig) -> ui.semantic.Fields:
    emojis = (
        Text.join(
            " ", (Text(t"{emoji_text(item.emoji)} ({item.direction}, {item.multiplier:g}x)") for item in board.emojis)
        )
        or "—"
    )
    return ui.fields(
        ui.field(tr(t"bot-starboard-screen-channel = Channel"), mention(board.channel_id, kind="channel")),
        ui.field(tr(t"bot-starboard-screen-post-threshold = Post threshold"), f"{board.required:g}"),
        ui.field(tr(t"bot-starboard-screen-removal-threshold = Removal threshold"), f"{board.required_remove:g}"),
        ui.field(tr(t"bot-starboard-screen-emojis = Emojis"), emojis),
    )


def _setting_form(setting: str, value: object) -> ui.forms.FormSpec[Request[Any, Any]]:
    label = setting.replace("_", " ").title()
    field: ui.forms.FormField[Any, Any]
    if setting == "channel_id":
        field = EntityField(
            key="value",
            label=label,
            default=value,
            entity_type=ui.entity.EntityType.CONVERSATION,
            channel_types=(discord.ChannelType.text,),
        )
    elif setting == "colour":
        field = ui.forms.ColorField(key="value", label=label, default=cast(int, value))
    elif EDITABLE_SETTINGS[setting] == "boolean":
        field = ui.forms.BoolField(key="value", label=label, default=bool(value))
    elif EDITABLE_SETTINGS[setting] == "threshold":
        field = ui.forms.FloatField(key="value", label=label, default=cast(float, value))
    elif EDITABLE_SETTINGS[setting] == "integer":
        field = ui.forms.IntField(key="value", label=label, default=cast(int, value))
    else:
        field = ui.forms.TextField(key="value", label=label, default=str(value), maximum=200)
    return ui.forms.FormSpec[Request[Any, Any]](label, (field,))


class _CreateBoardForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"bot-starboard-screen-create-starboard = Create starboard")

    name = ui.forms.TextField(label=tr(t"bot-starboard-screen-name = Name"), default="main", maximum=100)
    channel_id = EntityField(
        label=tr(t"starboard-destination-channel = Destination channel"),
        entity_type=ui.entity.EntityType.CONVERSATION,
        channel_types=(discord.ChannelType.text,),
    )
    required = ui.forms.FloatField(label=tr(t"bot-starboard-screen-post-threshold = Post threshold"), default=3.0)


class _EditEmojiForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"starboard-emoji-editor-title = Add or remove starboard emoji")

    emoji = ui.forms.TextField(label=tr(t"bot-starboard-screen-emoji = Emoji"), maximum=100)
    direction = ui.forms.ChoiceField[StarboardDirection](
        label=tr(t"bot-starboard-screen-direction = Direction"),
        default="up",
        options=(
            ui.forms.ChoiceOption("up", tr(t"bot-starboard-screen-up = Up"), "up"),
            ui.forms.ChoiceOption("down", tr(t"bot-starboard-screen-down = Down"), "down"),
        ),
    )
    multiplier = ui.forms.FloatField(label=tr(t"bot-starboard-screen-multiplier = Multiplier"), default=1.0)


class _EditWeightForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"starboard-role-multiplier-action = Set or remove role multiplier")

    role_id = EntityField(label=tr(t"starboard-role = Role"), entity_type=ui.entity.EntityType.ROLE)
    multiplier = ui.forms.FloatField(label=tr(t"bot-starboard-screen-multiplier = Multiplier"), default=1.0)
