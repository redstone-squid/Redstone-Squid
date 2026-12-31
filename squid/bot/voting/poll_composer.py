"""Compose a poll beside a preview of the card it will post."""

import csv
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import KW_ONLY, dataclass, replace
from typing import Any, Self, cast, override
from zoneinfo import ZoneInfo

import discord
import regex
from whenever import Instant

import squid_ui as ui
from squid.bot.chrome import CHROME
from squid.bot.ui import tr
from squid.bot.voting.poll_display import (
    CARD_SHORTENED,
    CARD_TOO_LONG,
    CardFit,
    poll_card,
    poll_choices,
    poll_deadline,
    poll_weights,
    voting_instructions,
)
from squid.core.times import InvalidTimeError, parse_time, parse_zone
from squid.core.voting.domain import (
    DEFAULT_ANNOUNCEMENT,
    MAX_POLL_DURATION_SECONDS,
    MIN_POLL_DURATION_SECONDS,
    GenericPoll,
    PollScope,
    ResultAnnouncement,
    RoleWeight,
    VoteAlias,
    VoteChoice,
    VoteKind,
    VoteMenu,
    VoteOption,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid.core.voting.schedules import ScheduledPoll
from squid_i18n import Text, md_tr, mention
from squid_ui.ext.discord import PressEvent, RenewEphemeral, Request, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.form_fields import EntityField
from squid_ui.ext.discord.target_types import ComponentsV2Target

_LEADING_EMOJI = regex.compile(
    r"<a?:\w+:\d+>"
    r"|[0-9#*]\uFE0F?\u20E3"
    r"|\p{Regional_Indicator}{2}"
    r"|(?:\p{Emoji_Presentation}|\p{Emoji}\uFE0F)[\p{Emoji_Modifier}\uFE0F]?(?:\u200D\p{Emoji}[\p{Emoji_Modifier}\uFE0F]*)*"
)
"""A custom or Unicode emoji. Characters that display as text by default, such as © or 2, do not count."""

MAX_POLL_DESCRIPTION_LENGTH = 1000

DEFAULT_POLL_CHOICES = "👍 Yes\n👎 No"

VISIBILITY_CHOICES: tuple[tuple[VoteVisibility, Text], ...] = (
    (VoteVisibility.ANONYMOUS_LIVE, tr(t"poll-results-live-anonymous = Live results · Anonymous votes")),
    (VoteVisibility.VISIBLE_LIVE, tr(t"poll-results-live-names = Live results · Public votes")),
    (VoteVisibility.ANONYMOUS_HIDDEN, tr(t"poll-results-hidden = Results after closing · Anonymous votes")),
)

SCOPE_CHOICES: tuple[tuple[PollScope, Text], ...] = (
    (PollScope.GUILD, tr(t"poll-where-channel = This channel")),
    (PollScope.NETWORK, tr(t"poll-where-every-server = This channel and every server's vote channel")),
)


_DURATION_LIMIT = tr(t"poll-setup-duration-out-of-range = Voting must last between 1 minute and 30 days.")
POLL_DURATION = ui.forms.DurationField(
    key="duration",
    label=tr(t"poll-form-duration = Duration"),
    description=tr(t"poll-form-duration-help = 1 minute to 30 days, e.g. 30m, 2h15m or 2 days."),
    minimum=MIN_POLL_DURATION_SECONDS,
    maximum=MAX_POLL_DURATION_SECONDS,
    chrome=replace(
        CHROME,
        form_duration_format=md_tr(t"poll-duration-format = Enter a duration such as `30m`, `2h15m` or `2 days`."),
        form_duration_minimum=lambda _: _DURATION_LIMIT,
        form_duration_maximum=lambda _: _DURATION_LIMIT,
    ),
)


def parse_poll_duration(value: str) -> int:
    """Apply the poll form's voting time rules to a command argument."""
    try:
        seconds = POLL_DURATION.parse(value)
    except ui.forms.FormValueError as error:
        raise InvalidVoteConfigurationError(error.message) from error
    assert seconds is not None
    return seconds


def parse_poll_choices(value: str) -> tuple[str, ...]:
    """Accept lines or CSV choices; line-separated choices may contain commas.

    Literal backslash-n sequences become line breaks. For one-line CSV input,
    quote a choice containing a comma, for example `"Red, white", Blue`.
    """
    value = value.replace("\\n", "\n").strip()
    if "\n" in value:
        return tuple(line.strip() for line in value.splitlines() if line.strip())
    try:
        choices = next(csv.reader([value], skipinitialspace=True, strict=True))
    except csv.Error as error:
        raise InvalidVoteConfigurationError(
            tr(t"poll-choices-quote = Unmatched quotation mark. Remove it or enter one choice per line.")
        ) from error
    if any(not choice.strip() for choice in choices):
        raise InvalidVoteConfigurationError(tr(t"poll-choices-empty = Empty choice. Check for an extra comma."))
    return tuple(choice.strip() for choice in choices)


def parse_option_lines(
    lines: Sequence[str],
    *,
    guild_id: int,
    palette: Sequence[str],
    emoji_is_usable: Callable[[str], bool] = lambda _emoji: True,
) -> VoteMenu:
    """Turn two to ten choices, each optionally starting with its emoji, into a menu.

    A choice without an emoji uses the palette entry at its position, counting earlier
    choices that brought their own. IDs are one-based strings in input order. Invalid
    counts, missing text, and unusable or repeated emojis raise `InvalidVoteConfigurationError`.
    """
    count = len(lines)
    if not 2 <= count <= 10:
        raise InvalidVoteConfigurationError(tr(t"poll-choices-count = Enter 2 to 10 choices. You entered {count}."))
    rows: list[tuple[VoteOption, VoteAlias]] = []
    seen: set[str] = set()
    for index, line in enumerate(lines):
        if match := _LEADING_EMOJI.match(line):
            emoji, label = match[0], line[match.end() :].strip()
        elif index < len(palette):
            emoji, label = palette[index], line
        else:
            raise InvalidVoteConfigurationError(
                tr(t"poll-choice-emoji-needed = Add an emoji to “{line}”, e.g. “🔴 Red”.")
            )
        shown = ui.emoji_text(emoji)
        if not label:
            raise InvalidVoteConfigurationError(tr(t"poll-choice-text-needed = Add a label after {shown}."))
        if not emoji_is_usable(emoji):
            raise InvalidVoteConfigurationError(
                tr(t"poll-choice-emoji-inaccessible = I can't access {shown}. Choose another emoji.")
            )
        if emoji in seen:
            raise InvalidVoteConfigurationError(
                tr(t"poll-choice-emoji-repeated = Each choice needs a unique emoji. {shown} is used twice.")
            )
        seen.add(emoji)
        option_id = str(index + 1)
        rows.append((VoteOption(option_id, VoteChoice.GENERIC, label=label), VoteAlias(option_id, emoji, guild_id)))
    return VoteMenu.of(rows)


DESCRIPTION_FIELD = ui.forms.TextAreaField(
    key="description",
    label=tr(t"poll-form-description = Description"),
    description=tr(t"poll-form-description-help = Supports Discord formatting."),
    maximum=MAX_POLL_DESCRIPTION_LENGTH,
    required=False,
)


@dataclass(frozen=True, slots=True)
class PollDraft:
    """What the author wrote. Keep invalid choices and voting times available for correction."""

    question: str = ""
    description: str = ""
    choices: str = DEFAULT_POLL_CHOICES
    visibility: VoteVisibility = VoteVisibility.ANONYMOUS_LIVE
    duration: str = "24h"
    starts: Instant | None = None
    start_text: str = ""
    timezone: str = "UTC"
    scope: PollScope = PollScope.GUILD
    multiple_choice: bool = False
    winner_count: int = 1
    role_weights: tuple[RoleWeight, ...] = ()
    """Starts as the server's defaults. A network poll ignores it."""
    announcement: ResultAnnouncement = DEFAULT_ANNOUNCEMENT

    def __post_init__(self) -> None:
        for name in ("question", "description"):
            object.__setattr__(self, name, getattr(self, name).replace("\\n", "\n").strip())

    def resolve_start(self) -> Self:
        """Anchor relative times once so editing the question never moves the start."""
        now = Instant.now()
        starts = self.starts
        if self.start_text and starts is None:
            starts = parse_time(self.start_text, parse_zone(self.timezone), now)
        if starts is not None and starts <= now:
            raise InvalidVoteConfigurationError(tr(t"poll-start-past = Choose a start time in the future."))
        return replace(self, starts=starts)

    @classmethod
    def from_schedule(cls, row: ScheduledPoll, timezone: str) -> Self:
        settings = row.settings
        return cls(
            question=settings.question,
            description=settings.description,
            choices="\n".join(f"{alias.emoji} {option.label}" for option, alias in settings.menu.rows()),
            duration=POLL_DURATION.formatter(settings.duration_seconds),
            scope=settings.scope,
            visibility=settings.visibility,
            multiple_choice=settings.multiple_choice,
            winner_count=settings.winner_count,
            role_weights=settings.role_weights,
            announcement=settings.announcement,
            starts=row.starts,
            timezone=timezone,
            start_text=row.starts.to_stdlib().astimezone(ZoneInfo(timezone)).strftime("%Y-%m-%d %H:%M"),
        )

    def form(self, default_count: int) -> ui.forms.FormSpec[Request[Any, Any]]:
        """Describe the poll's one form, filled in with this draft."""
        try:
            choices = "\n".join(parse_poll_choices(self.choices))
        except InvalidVoteConfigurationError:
            choices = self.choices
        if default_count >= 10:
            help_text = tr(t"poll-form-optional-emoji = Enter 2 to 10 choices. Emojis are optional.")
        elif default_count:
            first = default_count + 1
            help_text = tr(
                t"poll-form-partial-emoji = Enter 2 to 10 choices. Use a leading emoji on line {first} and beyond."
            )
        else:
            help_text = tr(t"poll-form-required-emoji = Enter 2 to 10 choices. Start each line with an emoji.")
        # Discord allows five fields, so where to post is chosen beside the form.
        fields: tuple[ui.forms.FormField[Any, Any], ...] = (
            ui.forms.TextAreaField(
                key="question",
                label=tr(t"bot-voting-poll-wizard-question = Question"),
                maximum=300,
            ),
            DESCRIPTION_FIELD,
            ui.forms.TextAreaField(
                key="choices",
                label=tr(t"poll-form-choices = Choices, one per line"),
                description=help_text,
                placeholder=tr(t"poll-form-choices-example = 🔴 Red\n    🔵 Blue"),
                maximum=1000,
            ),
            POLL_DURATION,
            ui.forms.ChoiceField(
                key="visibility",
                label=tr(t"poll-form-results = Results"),
                options=tuple(ui.forms.ChoiceOption(value.value, label, value) for value, label in VISIBILITY_CHOICES),
            ),
        )
        prefill = {
            "question": self.question,
            "description": self.description,
            "choices": choices,
            "duration": self.duration,
            "visibility": self.visibility,
        }
        return ui.forms.FormSpec[Request[Any, Any]](tr(t"poll-form-title = New poll"), fields, prefill=prefill)


class _RoleWeightForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"poll-weight-form-title = Vote weights")

    role = EntityField(label=tr(t"starboard-role = Role"), entity_type=ui.entity.EntityType.ROLE)
    multiplier = ui.forms.FloatField(
        label=tr(t"poll-weight-form-multiplier = Multiplier"),
        description=tr(t"poll-weight-form-help = Leave blank to remove this weight."),
        placeholder="1.5",
        required=False,
    )


class _AnnouncementForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"poll-announce-title = When the poll closes")

    channel = EntityField(
        label=tr(t"poll-announce-channel = Post the result in"),
        description=tr(t"poll-announce-channel-help = Leave empty to not post it. The poll itself always shows it."),
        entity_type=ui.entity.EntityType.CONVERSATION,
        channel_types=(
            discord.ChannelType.text,
            discord.ChannelType.news,
            discord.ChannelType.voice,
            discord.ChannelType.stage_voice,
            discord.ChannelType.public_thread,
            discord.ChannelType.private_thread,
            discord.ChannelType.news_thread,
        ),
        required=False,
    )
    dm_author = ui.forms.BoolField(label=tr(t"poll-announce-dm = Send me the result by DM"), required=False)


def winner_total(count: int) -> Text:
    """Say how many choices win, such as "3 winners"."""
    return tr(t"""
        poll-winner-total = {{ {count} ->
            [one] 1 winner
           *[other] {count} winners
        }}
        """)


type PublishPoll = Callable[[PollDraft, VoteMenu, int], Awaitable[None]]


class PollComposer(Screen[None]):
    """Edit a poll above the card it will post, then post it.

    Call `revise` before showing the screen so the first render has a preview.
    """

    palette: Callable[[int], Awaitable[tuple[str, ...]]]
    emoji_is_usable: Callable[[str], bool]
    publish: PublishPoll
    _: KW_ONLY
    author_discord_id: int
    guild_id: int
    channel_id: int
    allow_network: bool = False

    policy = ResponseSpec(
        timeout=3600,  # Long enough to renew: a private message can only be edited for 15 minutes.
        expiry=RenewEphemeral(),
        live_updates=True,
        session=SessionSpec("poll-composer", scope=ScopeKind.USER_GUILD),
    )

    default_count: int = ui.state(0)
    draft: PollDraft = ui.state(PollDraft())
    menu: VoteMenu | None = ui.state(None)
    """The draft's choices with their emojis, or None while they need fixing."""
    duration_seconds: int | None = ui.state(None)
    problem: Text | None = ui.state(None)
    shortened: bool = ui.state(False)
    """Whether the card will have to cut the description short."""
    posted: bool = ui.state(False)

    @property
    def ready(self) -> bool:
        """Whether the draft is complete enough to post."""
        return (
            bool(self.draft.question)
            and self.menu is not None
            and self.draft.winner_count < len(self.menu.options)
            and self.duration_seconds is not None
        )

    async def revise(self, draft: PollDraft) -> None:
        """Replace the draft, keeping what was typed even when it has a problem."""
        self.draft = draft
        self.menu = None
        self.duration_seconds = None
        self.problem = None
        self.shortened = False
        palette = await self.palette(self.guild_id)
        self.default_count = len(palette)
        try:
            self.draft = draft = draft.resolve_start()
            self.duration_seconds = parse_poll_duration(draft.duration)
            menu = parse_option_lines(
                parse_poll_choices(draft.choices),
                guild_id=self.guild_id,
                palette=palette,
                emoji_is_usable=self.emoji_is_usable,
            )
        except (InvalidTimeError, InvalidVoteConfigurationError) as error:
            self.problem = Text(error.message)
            return
        fit = CardFit.of(self._drafted(draft, menu, self.duration_seconds))
        self.shortened = fit is CardFit.SHORTENED
        if fit is CardFit.TOO_LONG:
            self.problem = CARD_TOO_LONG
            return
        self.menu = menu
        if draft.winner_count >= (count := len(menu.options)):
            maximum = winner_total(count - 1)
            self.problem = tr(t"poll-winner-limit = With {count} choices, you can have at most {maximum}.")

    def _drafted(self, draft: PollDraft, menu: VoteMenu, duration_seconds: int) -> VoteSessionSnapshot:
        """The session this draft would create, for measuring its card."""
        now = draft.starts or Instant.now()
        local = draft.scope is PollScope.GUILD
        return VoteSessionSnapshot(
            id=0,
            author_account_id=0,
            kind=VoteKind.GENERIC,
            status=VoteStatus.OPEN,
            result=VoteSessionResult.PENDING,
            thresholds=None,
            votes={},
            messages=(),
            created_at=now,
            menu=menu,
            poll=GenericPoll(
                draft.question,
                draft.visibility,
                now.add(seconds=duration_seconds),
                self.guild_id,
                role_weights=draft.role_weights if local else (),
                multiple_choice=draft.multiple_choice,
                description=draft.description,
                winner_count=draft.winner_count,
            ),
        )

    async def post(self) -> None:
        """Publish the poll, or keep the draft open and say what is in the way."""
        if not self.ready or self.menu is None or self.duration_seconds is None:
            return
        self.problem = None
        try:
            await self.publish(self.draft, self.menu, self.duration_seconds)
        except InvalidVoteConfigurationError as error:
            self.problem = Text(error.message)
        else:
            self.posted = True

    def posted_notice(self, request: Request | None = None) -> ui.semantic.Status:
        """Confirm the poll. A worker sends its card, so there is no message to link yet."""
        channel = mention(self.channel_id, kind="channel")
        if self.draft.starts:
            when = ui.timestamp(self.draft.starts.to_stdlib())
            command = (request or self).mention("polls")
            return ui.status(
                tr(t"poll-scheduled = Scheduled for {when} in {channel}. Manage it in {command}."), tone=ui.Tone.SUCCESS
            )
        return ui.status(
            tr(t"poll-posted = Posting poll in {channel}…"),
            tone=ui.Tone.SUCCESS,
        )

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        if self.posted:
            return (self.posted_notice(),)
        when = ui.timestamp(self.draft.starts.to_stdlib()) if self.draft.starts else None
        started = bool(self.draft.question)
        edit = ui.form_trigger(
            tr(t"poll-compose-edit = Edit") if started else tr(t"poll-compose-write = Write poll"),
            self.draft.form(self.default_count),
            on_submit=self._edited,
            tone=ui.Tone.NEUTRAL if self.ready else ui.Tone.INFO,
        )
        weights = ui.form_trigger(
            tr(t"poll-compose-weights = Vote weights"),
            _RoleWeightForm().spec(),
            on_submit=self._weight_edited,
        )
        timing = ui.form_trigger(
            tr(t"poll-start-button = Schedule"),
            ui.forms.FormSpec[Request[Any, Any]](
                tr(t"poll-start-title = When should voting open?"),
                (
                    ui.forms.TextField(
                        key="starts",
                        label=tr(t"poll-start-label = Start time"),
                        description=tr(
                            t"poll-start-hint = In 2h, tomorrow 18:00 or 2027-01-05 18:00 GMT+1. Clear to post now."
                        ),
                        required=False,
                        maximum=64,
                    ),
                    ui.forms.TextField(
                        key="timezone",
                        label=tr(t"poll-zone-label = Time zone"),
                        description=tr(
                            t"poll-zone-hint = A city such as Berlin, or an offset such as GMT+1. Your first city is saved in /settings."
                        ),
                        maximum=64,
                    ),
                ),
                prefill={"starts": self.draft.start_text, "timezone": self.draft.timezone},
            ),
            on_submit=self._start_changed,
        )
        announcement = ui.form_trigger(
            tr(t"poll-announce-button = Result announcement"),
            _AnnouncementForm(
                channel=(self.draft.announcement.channel_id or self.channel_id)
                if self.draft.announcement.in_channels
                else None,
                dm_author=self.draft.announcement.dm_author,
            ).spec(),
            on_submit=self._announcement_edited,
        )
        post = ui.action(
            tr(t"poll-compose-post = Post poll"),
            self._post,
            tone=ui.Tone.SUCCESS,
            available=self.ready,
        )
        multiple = ui.toggle(
            tr(t"poll-compose-multiple = Allow multiple"),
            on=self.draft.multiple_choice,
            on_change=self._multiple_changed,
        )
        scope = ui.choices(
            *(ui.choice(label, key=value.value) for value, label in SCOPE_CHOICES),
            selection=(self.draft.scope.value,),
            on_change=self._scope_changed,
        )
        return (
            ui.heading(tr(t"poll-compose-title = New poll")),
            self.problem is not None and ui.status(self.problem, tone=ui.Tone.DANGER),
            self.shortened and ui.status(CARD_SHORTENED, tone=ui.Tone.WARNING),
            when is not None and ui.paragraph(tr(t"poll-start-preview = Opens {when}")),
            *(self._preview() if started else ()),
            *(self._winners() if started else ()),
            started and self.allow_network and scope,
            # The control that moves the author forward leads the row.
            ui.action_row(
                *((post, edit) if self.ready else (edit, post)),
                timing,
                started and multiple,
            ),
            started and ui.action_row(announcement, self.draft.scope is PollScope.GUILD and weights),
        )

    def _winners(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        """How many choices win, for a multiple-choice poll with enough choices to have several."""
        if not self.draft.multiple_choice or self.menu is None:
            return ()
        most = len(self.menu.options) - 1
        if most == 1 and self.ready:
            return ()
        return (
            ui.choices(
                *(ui.choice(winner_total(count), key=count) for count in range(1, most + 1)),
                selection=(self.draft.winner_count,) if self.draft.winner_count <= most else (),
                on_change=self._winners_changed,
                placeholder=tr(t"poll-compose-winners = Number of winners"),
            ),
        )

    def _preview(self) -> Sequence[ui.Conditional[ui.LayoutNode[ComponentsV2Target, Request]]]:
        draft = self.draft
        rows = self.menu.rows() if self.menu is not None else None
        return (
            poll_card(
                draft.question,
                draft.description,
                self.author_discord_id,
                None,
                rows is not None
                and poll_choices((option.id, option.label or option.id, alias.emoji) for option, alias in rows),
                rows is not None and ui.divider(),
                self.duration_seconds is not None
                and ui.paragraph(poll_deadline((draft.starts or Instant.now()).add(seconds=self.duration_seconds))),
                voting_instructions(
                    draft.visibility, multiple_choice=draft.multiple_choice, winner_count=draft.winner_count
                ),
                draft.scope is PollScope.GUILD and poll_weights(draft.role_weights),
            ),
            draft.scope is PollScope.NETWORK and ui.note(tr(t"poll-compose-network = Posts to all servers.")),
            self._announcement_note(),
            ui.note(tr(t"poll-compose-final = Choices can't be changed after posting.")),
        )

    def _announcement_note(self) -> ui.Conditional[ui.LayoutNode[ComponentsV2Target, Request]]:
        """Say where the result goes, unless it is only posted beside the poll."""
        announcement = self.draft.announcement
        if announcement == DEFAULT_ANNOUNCEMENT:
            return None
        channel = mention(announcement.channel_id or self.channel_id, kind="channel")
        if not announcement.in_channels:
            return ui.note(
                tr(t"poll-announce-note-dm = Only you will be sent the result, by DM.")
                if announcement.dm_author
                else tr(t"poll-announce-note-none = The result won't be announced.")
            )
        if announcement.dm_author:
            return ui.note(
                tr(t"poll-announce-note-both = The result will be posted in {channel} and sent to you by DM.")
            )
        return ui.note(tr(t"poll-announce-note-channel = The result will be posted in {channel}."))

    async def _announcement_edited(self, event: ui.SubmitEvent[Request]) -> None:
        form = _AnnouncementForm.from_submission(event)
        channel_id = None if form.channel is None else cast(discord.abc.Snowflake, form.channel).id
        await self.revise(
            replace(
                self.draft,
                announcement=ResultAnnouncement(
                    in_channels=channel_id is not None,
                    # The poll's own channel is the default, not a choice to remember.
                    channel_id=None if channel_id == self.channel_id else channel_id,
                    dm_author=bool(form.dm_author),
                ),
            )
        )

    async def _start_changed(self, event: ui.SubmitEvent[Request]) -> None:
        await self.revise(
            replace(
                self.draft,
                start_text=str(event.values.get("starts") or "").strip(),
                timezone=str(event.values.get("timezone") or "UTC").strip(),
                starts=None,
            )
        )

    async def _edited(self, event: ui.SubmitEvent[Request]) -> None:
        values = event.values
        await self.revise(
            replace(
                self.draft,
                question=cast(str, values["question"]),
                description=cast("str | None", values.get("description")) or "",
                choices=cast(str, values["choices"]),
                visibility=cast(VoteVisibility, values["visibility"]),
                duration=cast(str, event.attempted["duration"]),
            )
        )

    async def _scope_changed(self, event: ui.ChoiceEvent[Request]) -> None:
        await self.revise(replace(self.draft, scope=PollScope(event.selected[0])))

    async def _multiple_changed(self, event: ui.ToggleEvent[Request]) -> None:
        # Only a multiple-choice poll has several winners.
        winner_count = self.draft.winner_count if event.value else 1
        await self.revise(replace(self.draft, multiple_choice=event.value, winner_count=winner_count))

    async def _winners_changed(self, event: ui.ChoiceEvent[Request, int]) -> None:
        await self.revise(replace(self.draft, winner_count=event.selected[0]))

    async def _weight_edited(self, event: ui.SubmitEvent[Request]) -> None:
        form = _RoleWeightForm.from_submission(event)
        role_id = cast(discord.abc.Snowflake, form.role).id
        weights = tuple(weight for weight in self.draft.role_weights if weight.role_id != role_id)
        if form.multiplier is not None:
            try:
                weights += (RoleWeight(self.guild_id, VoteKind.GENERIC, role_id, form.multiplier),)
            except InvalidVoteConfigurationError:
                await event.notice(
                    tr(t"settings-vote-multiplier-invalid = Enter a multiplier greater than zero, e.g. 1.5.")
                )
                return
        await self.revise(replace(self.draft, role_weights=weights))

    async def _post(self, event: PressEvent) -> None:
        await self.post()
        if self.posted:
            self.complete(event, None)
