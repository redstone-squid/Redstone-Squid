"""The starboard settings screen: a server's boards, and one page of settings for each."""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, Self, cast, override

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import Actor
from squid.core.edits.domain import EditTarget, EditValues
from squid.core.errors import ValidationError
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
)
from squid.core.starboard.application.snapshots import StarboardSnapshot
from squid.core.starboard.domain import StarboardDirection
from squid.core.starboard.models import StarboardConfig, StarboardEmoji
from squid_i18n import NUMBER, Text, emoji_text, md_tr, mention
from squid_ui.ext.discord import Request, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.form_fields import CheckboxGroupField, EntityField
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

type ChannelValidator = Callable[[int], Awaitable[None]]
type _Node = ui.LayoutNode[ComponentsV2Target, Request]
type _Control = ui.semantic.Action[Request] | ui.semantic.FormTrigger[Request]

SOURCE_LIMIT = 25
"""The most channels one Discord picker can hold."""

_SOURCE_TYPES = (
    ui.entity.ConversationType.GUILD_TEXT,
    ui.entity.ConversationType.GUILD_ANNOUNCEMENT,
    ui.entity.ConversationType.GUILD_FORUM,
    ui.entity.ConversationType.GUILD_MEDIA,
    ui.entity.ConversationType.GUILD_VOICE,
    ui.entity.ConversationType.GUILD_STAGE_VOICE,
    ui.entity.ConversationType.GUILD_PUBLIC_THREAD,
    ui.entity.ConversationType.GUILD_PRIVATE_THREAD,
    ui.entity.ConversationType.GUILD_ANNOUNCEMENT_THREAD,
)

RULE_SWITCHES: dict[str, Text] = {
    "self_vote": tr(t"starboard-switch-self-vote = Authors can vote for their own messages"),
    "allow_bots": tr(t"starboard-switch-bots = Messages from bots count"),
    "require_image": tr(t"starboard-switch-image = Only messages with an image count"),
    "remove_invalid_reactions": tr(t"starboard-switch-remove-invalid = Reactions that don't count are removed"),
}
"""The on-off settings about which votes count."""

POST_SWITCHES: dict[str, Text] = {
    "jump_to_message": tr(t"starboard-switch-jump = Links to the original message"),
    "attachments_list": tr(t"starboard-switch-attachments = Shows images and files"),
    "replied_to": tr(t"starboard-switch-reply = Links the message it replies to"),
    "ping_author": tr(t"starboard-switch-ping = Mentions the author"),
    "autoreact_upvote": tr(t"starboard-switch-react-up = Starts with the emojis that add to the score"),
    "autoreact_downvote": tr(t"starboard-switch-react-down = Starts with the emojis that take away from it"),
    "link_edits": tr(t"starboard-switch-edits = Updates when the original is edited"),
    "link_deletes": tr(t"starboard-switch-deletes = Goes away when the original is deleted"),
}
"""The on-off settings about how a post looks and follows its original."""

_MIN_AGE = ui.forms.DurationField[Literal[False]](
    label=tr(t"starboard-min-age = Wait before votes count"),
    description=tr(t"starboard-min-age-help = Like 10m or 2 hours. Leave empty to count votes right away."),
    required=False,
)
_MAX_AGE = ui.forms.DurationField[Literal[False]](
    label=tr(t"starboard-max-age = Stop counting votes after"),
    description=tr(t"starboard-max-age-help = Like 7 days. Leave empty to always count votes."),
    required=False,
)


def _options(switches: Mapping[str, Text]) -> tuple[ui.forms.ChoiceOption[str], ...]:
    return tuple(ui.forms.ChoiceOption(name, label, name) for name, label in switches.items())


class StarboardScreen(Screen):
    """A server's starboards.

    Grants held at open choose the visible controls. Each change rechecks them first.
    """

    policy = ResponseSpec(timeout=300, session=SessionSpec("starboard", scope=ScopeKind.USER_GUILD))

    def __init__(
        self,
        client: RedstoneSquid,
        *,
        guild_id: int,
        grants: Grants,
        actor: Callable[[], Awaitable[Actor]],
        validate_channel: ChannelValidator,
        role_label: Callable[[int], ui.TextLike],
    ) -> None:
        self._guild_id = guild_id
        self.grants = grants
        self.validate_channel = validate_channel
        self.role_label = role_label
        self.edits = EditController(client, actor, self.boards.reload)
        self.confirmation = Confirmation(grants)
        self.navigation = widgets.Navigation()
        # Kept for the session, so a board keeps its tab across saves.
        self._editors: dict[int, _BoardEditor] = {}
        self._browser = widgets.Browser[StarboardConfig, ComponentsV2Target, Request](
            lambda: tuple(snapshot.config() for snapshot in self.boards.latest_value.values()),
            key="boards",
            identity=lambda board: str(board.id),
            label=lambda board: board.name,
            summary=_board_row,
            detail=lambda board: self._editors[board.id],
            pagination=ui.pages.auto(size=10),
            empty=tr(
                t"starboard-none-configured = No starboards yet. A starboard reposts messages that get enough "
                t"reactions, so good ones are easy to find later."
            ),
        )

    @ui.resource
    async def boards(self) -> Mapping[int, StarboardSnapshot]:
        starboards = (await self.edits.application()).starboards
        boards = {snapshot.id: snapshot for snapshot in await starboards.snapshots(self._guild_id)}
        # The frame needs an open board's controls, and components cannot be created while rendering.
        for board_id in boards.keys() - self._editors.keys():
            self._editors[board_id] = _BoardEditor(self, board_id)
        return boards

    @override
    def render(self) -> ScreenFrame:
        ui.provide(widgets.navigation.current, self.navigation)
        # Which board is open is only known once the boards have loaded.
        opened = None if self.boards.latest_ready is None else self._opened
        return ScreenFrame(
            title=tr(t"bot-starboard-screen-starboards = Starboards") if opened is None else opened.name,
            body=self.boards.render(lambda _: self._browser),
            interrupt=self.confirmation.pending,
            actions=(self._create_control(),) if opened is None else opened.actions(),
        )

    @property
    def _opened(self) -> _BoardEditor | None:
        board = self._browser.opened
        return None if board is None or board.id not in self.boards.latest_value else self._editors[board.id]

    def _create_control(self) -> ui.Conditional[_Control]:
        return STARBOARD_BOARD_CREATE in self.grants and ui.form_trigger(
            tr(t"bot-starboard-screen-create-starboard = Create starboard"),
            _CreateBoardForm().spec(),
            key="create-board",
            on_submit=self._create,
        )

    @requires_grant(STARBOARD_BOARD_CREATE)
    async def _create[ContextT](self, event: ui.SubmitEvent[ContextT]) -> None:
        form = _CreateBoardForm.from_submission(event)
        channel_id = cast(discord.abc.Snowflake, form.channel_id).id
        await self.validate_channel(channel_id)
        identity = await (await self.edits.application()).starboards.reserve_id()
        created = StarboardConfig(
            id=identity,
            guild_id=self._guild_id,
            channel_id=channel_id,
            name=form.name,
            required=form.required,
            emojis=(
                StarboardEmoji(emoji="⭐", direction="up", position=0),
                StarboardEmoji(emoji="💩", direction="down", position=1),
            ),
        )
        values = BoardPresence(**BoardValues.capture(StarboardSnapshot.capture(created, {})).model_dump(), present=True)
        await self.edits.bind(STARBOARD_CREATE, EditTarget.starboard(identity), 0).save(
            values.values(), tr(t"starboard-history-create = Create starboard")
        )


class _BoardEditor(ui.Component[ComponentsV2Target, Request]):
    """One board's settings, drawn from the screen's latest snapshot.

    The screen's frame shows its `name` and `actions`.
    """

    def __init__(self, screen: StarboardScreen, board_id: int) -> None:
        self._screen = screen
        self._board_id = board_id
        # The board can be deleted while this editor's Back steps remain.
        self._emojis = widgets.Browser[StarboardEmoji, ComponentsV2Target, Request](
            lambda: board.aliases() if (board := screen.boards.latest_value.get(board_id)) else (),
            key="emojis",
            identity=lambda item: item.emoji,
            label=lambda item: item.emoji,
            summary=_emoji_row,
            detail=self._emoji_detail,
            empty=tr(t"starboard-no-emojis = No emojis, so no message can reach this starboard."),
        )
        self._weights = widgets.Browser[tuple[int, float], ComponentsV2Target, Request](
            lambda: board.weights if (board := screen.boards.latest_value.get(board_id)) else (),
            key="weights",
            identity=lambda item: str(item[0]),
            label=lambda item: screen.role_label(item[0]),
            summary=_weight_row,
            detail=self._weight_detail,
            empty=tr(t"starboard-no-weights = Everyone's reaction counts the same."),
        )
        self._tabs = widgets.Tabs[ComponentsV2Target, Request](
            (
                widgets.Tab("channels", tr(t"starboard-tab-channels = Channels"), self._channels),
                widgets.Tab("rules", tr(t"starboard-tab-rules = Rules"), self._rules),
                widgets.Tab("posts", tr(t"starboard-tab-posts = Posts"), self._posts),
                widgets.Tab("emojis", tr(t"bot-starboard-screen-emojis = Emojis"), self._emoji_tab),
                widgets.Tab("weights", tr(t"bot-starboard-screen-role-weights = Role weights"), self._weight_tab),
            ),
            key="board-editor",
        )

    @property
    def grants(self) -> Grants:
        return self._screen.grants

    @property
    def _snapshot(self) -> StarboardSnapshot:
        return self._screen.boards.latest_value[self._board_id]

    @property
    def name(self) -> str:
        return self._snapshot.config().name

    @property
    def _editable(self) -> bool:
        return STARBOARD_BOARD_EDIT in self.grants

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        board = self._snapshot.config()
        return (
            not board.enabled
            and ui.status(
                tr(t"starboard-off = Off. Reactions are not counted and no new messages are posted."),
                tone=ui.Tone.WARNING,
            ),
            self._tabs,
        )

    def actions(self) -> tuple[ui.Conditional[_Control], ...]:
        """The controls for the board as a whole."""
        snapshot = self._snapshot
        board = snapshot.config()
        return (
            self._editable
            and ui.action(
                tr(t"starboard-turn-off = Turn off") if board.enabled else tr(t"starboard-turn-on = Turn on"),
                partial(self._set_enabled, snapshot, not board.enabled),
                key="toggle-board",
                tone=ui.Tone.NEUTRAL if board.enabled else ui.Tone.SUCCESS,
            ),
            self._editable
            and self._settings_form(tr(t"starboard-rename = Rename"), _RenameForm.of(board), key="rename-board"),
            STARBOARD_BOARD_DELETE in self.grants
            and ui.action(
                tr(t"bot-starboard-screen-delete = Delete"),
                partial(self._request_delete, snapshot),
                key="delete-board",
                tone=ui.Tone.DANGER,
            ),
        )

    def _channels(self) -> tuple[ui.Conditional[_Node], ...]:
        snapshot = self._snapshot
        board = snapshot.config()
        if board.sources is None:
            sources = tr(t"starboard-every-channel = Every channel")
            explanation = tr(
                t"starboard-every-channel-help = Messages from a private channel are only posted if everyone who can "
                t"read the starboard can read that channel too."
            )
        elif board.sources:
            sources = Text.join(", ", (mention(channel_id, kind="channel") for channel_id in board.sources))
            explanation = tr(
                t"starboard-chosen-channels-help = Their threads count too. Messages from these channels are posted "
                t"even if the channel is private."
            )
        else:
            sources = tr(t"starboard-no-channels = None. The chosen channels were deleted.")
            explanation = None
        return (
            ui.fields(
                ui.field(tr(t"starboard-posts-to = Posts to"), mention(board.channel_id, kind="channel")),
                ui.field(tr(t"starboard-reads-from = Takes messages from"), sources),
            ),
            explanation is not None and ui.note(explanation),
            self._editable
            and ui.entity_picker(
                key="destination",
                entity_type=ui.entity.EntityType.CONVERSATION,
                selection=(ui.entity.EntityRef(ui.entity.EntityKind.CONVERSATION, board.channel_id),),
                on_change=partial(self._set_destination, snapshot),
                conversation_types=(ui.entity.ConversationType.GUILD_TEXT,),
                placeholder=tr(t"starboard-choose-destination = Where to post"),
            ),
            self._editable
            and ui.entity_picker(
                key="sources",
                entity_type=ui.entity.EntityType.CONVERSATION,
                selection=tuple(
                    ui.entity.EntityRef(ui.entity.EntityKind.CONVERSATION, channel_id)
                    for channel_id in (board.sources or ())[:SOURCE_LIMIT]
                ),
                on_change=partial(self._set_sources, snapshot),
                minimum=0,
                maximum=SOURCE_LIMIT,
                conversation_types=_SOURCE_TYPES,
                placeholder=tr(t"starboard-choose-sources = Only take messages from these channels"),
            ),
            self._editable
            and board.sources is not None
            and ui.action_row(
                ui.action(
                    tr(t"starboard-use-every-channel = Use every channel"),
                    partial(self._use_every_channel, snapshot),
                    key="every-channel",
                )
            ),
        )

    def _rules(self) -> tuple[ui.Conditional[_Node], ...]:
        snapshot = self._snapshot
        board = snapshot.config()
        required, removed = board.required, board.required_remove
        return (
            ui.fields(
                ui.field(
                    tr(t"starboard-post-at = Post at"),
                    tr(
                        t"""
                        starboard-score = {{ {NUMBER(required, maximum_significant_digits=6)} ->
                            [one] {NUMBER(required, maximum_significant_digits=6)} point
                           *[other] {NUMBER(required, maximum_significant_digits=6)} points
                        }}
                        """
                    ),
                ),
                ui.field(
                    tr(t"starboard-remove-at = Remove at"),
                    tr(
                        t"""
                        starboard-score-or-less = {{ {NUMBER(removed, maximum_significant_digits=6)} ->
                            [one] {NUMBER(removed, maximum_significant_digits=6)} point or fewer
                           *[other] {NUMBER(removed, maximum_significant_digits=6)} points or fewer
                        }}
                        """
                    ),
                ),
                ui.field(tr(t"starboard-message-age = Message age"), _age_range(board)),
            ),
            _checklist(board, RULE_SWITCHES),
            self._editable
            and ui.action_row(
                self._settings_form(tr(t"starboard-edit-rules = Edit rules"), _RulesForm.of(board), key="edit-rules")
            ),
        )

    def _posts(self) -> tuple[ui.Conditional[_Node], ...]:
        snapshot = self._snapshot
        board = snapshot.config()
        return (
            ui.fields(
                ui.field(tr(t"starboard-score-emoji = Score emoji"), emoji_text(board.display_emoji)),
                ui.field(tr(t"starboard-colour = Colour"), f"#{board.colour:06X}"),
            ),
            _checklist(board, POST_SWITCHES),
            self._editable
            and ui.action_row(
                self._settings_form(tr(t"starboard-edit-posts = Edit posts"), _PostsForm.of(board), key="edit-posts")
            ),
        )

    def _emoji_tab(self) -> tuple[ui.Conditional[_Node], ...]:
        return (
            self._emojis,
            STARBOARD_EMOJI_EDIT in self.grants
            and self._emojis.opened is None
            and ui.action_row(
                ui.form_trigger(
                    tr(t"starboard-add-emoji = Add emoji"),
                    _AddEmojiForm().spec(),
                    key="add-emoji",
                    on_submit=partial(self._add_emoji, self._snapshot),
                )
            ),
        )

    def _emoji_detail(self, item: StarboardEmoji) -> tuple[ui.Conditional[_Node], ...]:
        snapshot = self._snapshot
        return (
            ui.paragraph(_emoji_row(item)),
            STARBOARD_EMOJI_EDIT in self.grants
            and ui.action_row(
                ui.form_trigger(
                    tr(t"starboard-edit = Edit"),
                    _EmojiForm(direction=item.direction, multiplier=item.multiplier).spec(),
                    key="edit-emoji",
                    on_submit=partial(self._edit_emoji, snapshot, item.emoji),
                ),
                ui.action(
                    tr(t"starboard-remove = Remove"),
                    partial(self._remove_emoji, snapshot, item.emoji),
                    key="remove-emoji",
                    tone=ui.Tone.DANGER,
                ),
            ),
        )

    def _weight_tab(self) -> tuple[ui.Conditional[_Node], ...]:
        return (
            self._weights,
            bool(self._snapshot.weights)
            and self._weights.opened is None
            and ui.note(
                tr(t"starboard-weights-help = Someone with several of these roles uses the highest multiplier.")
            ),
            STARBOARD_WEIGHT_EDIT in self.grants
            and self._weights.opened is None
            and ui.action_row(
                ui.form_trigger(
                    tr(t"starboard-add-weight = Add role weight"),
                    _AddWeightForm().spec(),
                    key="add-weight",
                    on_submit=partial(self._add_weight, self._snapshot),
                )
            ),
        )

    def _weight_detail(self, item: tuple[int, float]) -> tuple[ui.Conditional[_Node], ...]:
        snapshot = self._snapshot
        role_id, multiplier = item
        return (
            ui.paragraph(_weight_row(item)),
            STARBOARD_WEIGHT_EDIT in self.grants
            and ui.action_row(
                ui.form_trigger(
                    tr(t"starboard-edit = Edit"),
                    _WeightForm(multiplier=multiplier).spec(),
                    key="edit-weight",
                    on_submit=partial(self._edit_weight, snapshot, role_id),
                ),
                ui.action(
                    tr(t"starboard-remove = Remove"),
                    partial(self._remove_weight, snapshot, role_id),
                    key="remove-weight",
                    tone=ui.Tone.DANGER,
                ),
            ),
        )

    def _settings_form(self, label: ui.TextLike, form: _SettingsForm, *, key: str) -> ui.semantic.FormTrigger[Request]:
        """Edit some of the board's settings. A combination the board refuses reopens the form."""
        snapshot = self._snapshot

        def problems(values: Mapping[str, object]) -> Iterable[ui.forms.FormIssue]:
            try:
                _with_settings(snapshot, form.bound(values).settings()).config()
            except ValidationError as error:
                return (ui.forms.FormError(error.message),)
            return ()

        return ui.form_trigger(
            label,
            replace(form.spec(), validator=problems),
            key=key,
            on_submit=partial(self._save_settings, snapshot, form),
        )

    async def _save(self, before: StarboardSnapshot, after: StarboardSnapshot) -> None:
        edits = self._screen.edits
        await edits.bind(STARBOARD_EDIT, EditTarget.starboard(before.id), before.revision).save(
            BoardValues.capture(after).values(), tr(t"starboard-history-edit = Edit starboard")
        )

    async def _save_emojis(self, before: StarboardSnapshot, emojis: Iterable[StarboardEmoji]) -> None:
        rows = tuple((item.emoji, item.direction, item.multiplier, index) for index, item in enumerate(emojis))
        await self._save(before, replace(before, emojis=rows))

    async def _save_weights(self, before: StarboardSnapshot, weights: Mapping[int, float]) -> None:
        await self._save(before, replace(before, weights=tuple(sorted(weights.items()))))

    @requires_grant(STARBOARD_BOARD_EDIT)
    async def _save_settings[ContextT](
        self, before: StarboardSnapshot, form: _SettingsForm, event: ui.SubmitEvent[ContextT]
    ) -> None:
        await self._save(before, _with_settings(before, form.bound(event.values).settings()))

    @requires_grant(STARBOARD_BOARD_EDIT)
    async def _set_enabled(self, before: StarboardSnapshot, enabled: bool, event: ui.ActionEvent[Any]) -> None:
        await self._save(before, _with_settings(before, {"enabled": enabled}))

    @requires_grant(STARBOARD_BOARD_EDIT)
    async def _set_destination(self, before: StarboardSnapshot, event: ui.EntityEvent[Any]) -> None:
        channel_id = int(event.selected[0].id)
        await self._screen.validate_channel(channel_id)
        await self._save(before, _with_settings(before, {"channel_id": channel_id}))

    @requires_grant(STARBOARD_BOARD_EDIT)
    async def _set_sources(self, before: StarboardSnapshot, event: ui.EntityEvent[Any]) -> None:
        sources = tuple(sorted(int(channel.id) for channel in event.selected))
        await self._save(before, replace(before, sources=sources or None))

    @requires_grant(STARBOARD_BOARD_EDIT)
    async def _use_every_channel(self, before: StarboardSnapshot, event: ui.ActionEvent[Any]) -> None:
        await self._save(before, replace(before, sources=None))

    @requires_grant(STARBOARD_EMOJI_EDIT)
    async def _add_emoji[ContextT](self, before: StarboardSnapshot, event: ui.SubmitEvent[ContextT]) -> None:
        form = _AddEmojiForm.from_submission(event)
        added = StarboardEmoji(emoji=form.emoji.strip(), direction=form.direction, multiplier=form.multiplier)
        await self._save_emojis(before, (*before.aliases(), added))

    @requires_grant(STARBOARD_EMOJI_EDIT)
    async def _edit_emoji[ContextT](
        self, before: StarboardSnapshot, emoji: str, event: ui.SubmitEvent[ContextT]
    ) -> None:
        form = _EmojiForm.from_submission(event)
        edited = StarboardEmoji(emoji=emoji, direction=form.direction, multiplier=form.multiplier)
        await self._save_emojis(before, (edited if item.emoji == emoji else item for item in before.aliases()))

    @requires_grant(STARBOARD_EMOJI_EDIT)
    async def _remove_emoji(self, before: StarboardSnapshot, emoji: str, event: ui.ActionEvent[Any]) -> None:
        await self._save_emojis(before, (item for item in before.aliases() if item.emoji != emoji))

    @requires_grant(STARBOARD_WEIGHT_EDIT)
    async def _add_weight[ContextT](self, before: StarboardSnapshot, event: ui.SubmitEvent[ContextT]) -> None:
        form = _AddWeightForm.from_submission(event)
        role_id = cast(discord.abc.Snowflake, form.role_id).id
        await self._save_weights(before, dict(before.weights) | {role_id: form.multiplier})

    @requires_grant(STARBOARD_WEIGHT_EDIT)
    async def _edit_weight[ContextT](
        self, before: StarboardSnapshot, role_id: int, event: ui.SubmitEvent[ContextT]
    ) -> None:
        multiplier = _WeightForm.from_submission(event).multiplier
        await self._save_weights(before, dict(before.weights) | {role_id: multiplier})

    @requires_grant(STARBOARD_WEIGHT_EDIT)
    async def _remove_weight(self, before: StarboardSnapshot, role_id: int, event: ui.ActionEvent[Any]) -> None:
        await self._save_weights(before, {key: value for key, value in before.weights if key != role_id})

    @requires_grant(STARBOARD_BOARD_DELETE)
    async def _request_delete(self, snapshot: StarboardSnapshot, event: ui.ActionEvent[Any]) -> None:
        board_name = snapshot.config().name
        delete = self._screen.edits.bind(STARBOARD_DELETE, EditTarget.starboard(snapshot.id), snapshot.revision)
        title = tr(t"bot-starboard-screen-delete-starboard = Delete starboard")

        async def confirmed(_event: ui.ActionEvent[Any]) -> None:
            await delete.save(EditValues.of({}), title)

        self._screen.confirmation.ask(
            title,
            md_tr(t"starboard-delete-confirmation = Delete **{board_name}** and stop posting new messages to it?"),
            confirm=tr(t"bot-starboard-screen-delete = Delete"),
            on_confirm=confirmed,
            note=tr(t"starboard-delete-final = This cannot be undone. To stop it for a while, turn it off instead."),
            requires=(STARBOARD_BOARD_DELETE,),
            key="delete-starboard",
        )


def _with_settings(snapshot: StarboardSnapshot, changes: Mapping[str, object]) -> StarboardSnapshot:
    return replace(snapshot, settings=tuple((key, changes.get(key, value)) for key, value in snapshot.settings))


def _board_row(board: StarboardConfig) -> ui.TextLike:
    name, channel, required = board.name, mention(board.channel_id, kind="channel"), board.required
    row = md_tr(
        t"""
        starboard-row = {{ {NUMBER(required, maximum_significant_digits=6)} ->
            [one] **{name}** · posts to {channel} at {NUMBER(required, maximum_significant_digits=6)} point
           *[other] **{name}** · posts to {channel} at {NUMBER(required, maximum_significant_digits=6)} points
        }}
        """
    )
    return row if board.enabled else Text.join(" · ", (row, tr(t"starboard-row-off = off")))


def _emoji_row(item: StarboardEmoji) -> ui.TextLike:
    direction = (
        tr(t"starboard-emoji-up = adds to the score")
        if item.direction == "up"
        else tr(t"starboard-emoji-down = takes away from the score")
    )
    parts: tuple[ui.TextLike, ...] = (emoji_text(item.emoji), direction)
    return Text.join(" · ", parts if item.multiplier == 1 else (*parts, f"{item.multiplier:g}x"))


def _weight_row(item: tuple[int, float]) -> ui.TextLike:
    return Text.join(" · ", (mention(item[0], kind="role"), f"{item[1]:g}x"))


def _checklist(board: StarboardConfig, switches: Mapping[str, Text]) -> _Node:
    return ui.lines(
        *(Text.join(" ", ("✅" if getattr(board, name) else "⬜", label)) for name, label in switches.items())
    )


def _age_range(board: StarboardConfig) -> ui.TextLike:
    youngest, oldest = (_MIN_AGE.formatter(age) for age in (board.min_age_seconds, board.max_age_seconds))
    if board.min_age_seconds and board.max_age_seconds:
        return tr(t"starboard-age-between = Between {youngest} and {oldest}")
    if board.min_age_seconds:
        return tr(t"starboard-age-at-least = At least {youngest}")
    if board.max_age_seconds:
        return tr(t"starboard-age-at-most = At most {oldest}")
    return tr(t"starboard-age-any = Any")


class _SettingsForm(ui.forms.Form[Request[Any, Any]]):
    """A form over some of a board's settings, saved together."""

    def settings(self) -> dict[str, object]:
        """The submitted settings by name."""
        raise NotImplementedError


class _RenameForm(_SettingsForm):
    title = tr(t"starboard-rename-title = Rename starboard")

    name = ui.forms.TextField(label=tr(t"bot-starboard-screen-name = Name"), maximum=100)

    @classmethod
    def of(cls, board: StarboardConfig) -> Self:
        return cls(name=board.name)

    @override
    def settings(self) -> dict[str, object]:
        return {"name": self.name}


class _RulesForm(_SettingsForm):
    title = tr(t"starboard-edit-rules = Edit rules")

    required = ui.forms.FloatField(
        label=tr(t"starboard-post-at = Post at"),
        description=tr(t"starboard-post-at-help = Points a message needs. Most reactions add 1."),
    )
    required_remove = ui.forms.FloatField(
        label=tr(t"starboard-remove-at = Remove at"),
        description=tr(t"starboard-remove-at-help = A posted message is taken down at this many points or fewer."),
    )
    min_age_seconds = _MIN_AGE
    max_age_seconds = _MAX_AGE
    switches = CheckboxGroupField[str, Literal[False]](
        label=tr(t"starboard-votes = Votes"), options=_options(RULE_SWITCHES), required=False
    )

    @classmethod
    def of(cls, board: StarboardConfig) -> Self:
        return cls(
            required=board.required,
            required_remove=board.required_remove,
            min_age_seconds=board.min_age_seconds or None,
            max_age_seconds=board.max_age_seconds or None,
            switches=tuple(name for name in RULE_SWITCHES if getattr(board, name)),
        )

    @override
    def settings(self) -> dict[str, object]:
        return {
            "required": self.required,
            "required_remove": self.required_remove,
            "min_age_seconds": self.min_age_seconds or 0,
            "max_age_seconds": self.max_age_seconds or 0,
            **{name: name in (self.switches or ()) for name in RULE_SWITCHES},
        }


class _PostsForm(_SettingsForm):
    title = tr(t"starboard-edit-posts = Edit posts")

    display_emoji = ui.forms.TextField(
        label=tr(t"starboard-score-emoji = Score emoji"),
        description=tr(t"starboard-score-emoji-help = Shown next to the score."),
        maximum=100,
    )
    colour = ui.forms.ColorField(label=tr(t"starboard-colour = Colour"))
    switches = CheckboxGroupField[str, Literal[False]](
        label=tr(t"starboard-each-post = Each post"), options=_options(POST_SWITCHES), required=False
    )

    @classmethod
    def of(cls, board: StarboardConfig) -> Self:
        return cls(
            display_emoji=board.display_emoji,
            colour=board.colour,
            switches=tuple(name for name in POST_SWITCHES if getattr(board, name)),
        )

    @override
    def settings(self) -> dict[str, object]:
        return {
            "display_emoji": self.display_emoji,
            "colour": self.colour,
            **{name: name in (self.switches or ()) for name in POST_SWITCHES},
        }


class _CreateBoardForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"bot-starboard-screen-create-starboard = Create starboard")

    name = ui.forms.TextField(
        label=tr(t"bot-starboard-screen-name = Name"),
        description=tr(t"starboard-name-help = Tells your starboards apart."),
        default="starboard",
        maximum=100,
    )
    channel_id = EntityField(
        label=tr(t"starboard-choose-destination = Where to post"),
        entity_type=ui.entity.EntityType.CONVERSATION,
        channel_types=(discord.ChannelType.text,),
    )
    required = ui.forms.FloatField(
        label=tr(t"starboard-post-at = Post at"),
        description=tr(t"starboard-post-at-help = Points a message needs. Most reactions add 1."),
        default=3.0,
    )


class _EmojiForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"starboard-edit-emoji = Edit emoji")

    direction = ui.forms.ChoiceField[StarboardDirection](
        label=tr(t"starboard-emoji-effect = What a reaction does"),
        default="up",
        options=(
            ui.forms.ChoiceOption("up", tr(t"starboard-emoji-adds = Adds to the score"), "up"),
            ui.forms.ChoiceOption("down", tr(t"starboard-emoji-subtracts = Takes away from the score"), "down"),
        ),
    )
    multiplier = ui.forms.FloatField(label=tr(t"starboard-emoji-worth = Points per reaction"), default=1.0)


class _AddEmojiForm(_EmojiForm):
    title = tr(t"starboard-add-emoji = Add emoji")

    emoji = ui.forms.TextField(
        label=tr(t"bot-starboard-screen-emoji = Emoji"),
        description=tr(t"starboard-emoji-help = One emoji, such as 🌟, or a custom one like <:name:id>."),
        maximum=100,
    )


class _WeightForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"starboard-edit-weight = Edit role weight")

    multiplier = ui.forms.FloatField(
        label=tr(t"bot-starboard-screen-multiplier = Multiplier"),
        description=tr(t"starboard-multiplier-help = 2 makes each of their reactions count twice."),
        default=2.0,
    )


class _AddWeightForm(_WeightForm):
    title = tr(t"starboard-add-weight = Add role weight")

    role_id = EntityField(label=tr(t"starboard-role = Role"), entity_type=ui.entity.EntityType.ROLE)
