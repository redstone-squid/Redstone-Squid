"""Compose a poll beside a preview of the card it will post."""

import csv
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast, override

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
from squid.core.voting.domain import (
    MAX_POLL_DURATION_SECONDS,
    MIN_POLL_DURATION_SECONDS,
    GenericPoll,
    PollScope,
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
    (VoteVisibility.ANONYMOUS_LIVE, tr(t"poll-results-live-anonymous = Live, anonymous")),
    (VoteVisibility.VISIBLE_LIVE, tr(t"poll-results-live-names = Live, voters named")),
    (VoteVisibility.ANONYMOUS_HIDDEN, tr(t"poll-results-hidden = Hidden until the poll closes, anonymous")),
)

SCOPE_CHOICES: tuple[tuple[PollScope, Text], ...] = (
    (PollScope.GUILD, tr(t"poll-where-channel = This channel")),
    (PollScope.NETWORK, tr(t"poll-where-every-server = This channel and every server's vote channel")),
)


_DURATION_LIMIT = tr(t"poll-setup-duration-out-of-range = Voting must last between 1 minute and 30 days.")
POLL_DURATION = ui.forms.DurationField(
    key="duration",
    label=tr(t"poll-form-duration = Voting time"),
    description=tr(t"poll-form-duration-help = Like 30m, 2h15m or 2 days. Up to 30 days."),
    minimum=MIN_POLL_DURATION_SECONDS,
    maximum=MAX_POLL_DURATION_SECONDS,
    chrome=replace(
        CHROME,
        form_duration_format=md_tr(t"poll-duration-format = Write the voting time like `30m`, `2h15m` or `2 days`."),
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
            tr(t'poll-choices-quote = A choice has an unmatched " mark. Remove it, or put each choice on its own line.')
        ) from error
    if any(not choice.strip() for choice in choices):
        raise InvalidVoteConfigurationError(
            tr(t"poll-choices-empty = One of the choices is empty. Check for an extra comma.")
        )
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
        raise InvalidVoteConfigurationError(
            tr(t"poll-choices-count = A poll needs 2 to 10 choices. This one has {count}.")
        )
    rows: list[tuple[VoteOption, VoteAlias]] = []
    seen: set[str] = set()
    for index, line in enumerate(lines):
        if match := _LEADING_EMOJI.match(line):
            emoji, label = match[0], line[match.end() :].strip()
        elif index < len(palette):
            emoji, label = palette[index], line
        else:
            raise InvalidVoteConfigurationError(
                tr(
                    t"poll-choice-emoji-needed = This server has no default emoji for “{line}”. Start it with one, like “🔴 Red”."
                )
            )
        shown = ui.emoji_text(emoji)
        if not label:
            raise InvalidVoteConfigurationError(tr(t"poll-choice-text-needed = Write some text after {shown}."))
        if not emoji_is_usable(emoji):
            raise InvalidVoteConfigurationError(
                tr(t"poll-choice-emoji-inaccessible = I can't use {shown} because I'm not in the server it comes from.")
            )
        if emoji in seen:
            raise InvalidVoteConfigurationError(
                tr(t"poll-choice-emoji-repeated = Two choices use {shown}. Give each its own emoji.")
            )
        seen.add(emoji)
        option_id = str(index + 1)
        rows.append((VoteOption(option_id, VoteChoice.GENERIC, label=label), VoteAlias(option_id, emoji, guild_id)))
    return VoteMenu.of(rows)


DESCRIPTION_FIELD = ui.forms.TextAreaField(
    key="description",
    label=tr(t"poll-form-description = Description"),
    description=tr(t"poll-form-description-help = Shown under the question. You can use Discord formatting."),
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
    scope: PollScope = PollScope.GUILD
    multiple_choice: bool = False
    winner_count: int = 1
    role_weights: tuple[RoleWeight, ...] = ()
    """Starts as the server's defaults. A network poll ignores it."""

    def __post_init__(self) -> None:
        for name in ("question", "description"):
            object.__setattr__(self, name, getattr(self, name).replace("\\n", "\n").strip())

    def form(self) -> ui.forms.FormSpec[Request[Any, Any]]:
        """Describe the poll's one form, filled in with this draft."""
        try:
            choices = "\n".join(parse_poll_choices(self.choices))
        except InvalidVoteConfigurationError:
            choices = self.choices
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
                description=tr(t"poll-form-choices-help = 2 to 10. Start a line with an emoji to use it."),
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
        return ui.forms.FormSpec[Request[Any, Any]](tr(t"poll-form-title = Your poll"), fields, prefill=prefill)


class _RoleWeightForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"poll-weight-form-title = Role weights")

    role = EntityField(label=tr(t"starboard-role = Role"), entity_type=ui.entity.EntityType.ROLE)
    multiplier = ui.forms.FloatField(
        label=tr(t"poll-weight-form-multiplier = Multiplier"),
        description=tr(t"poll-weight-form-help = Leave empty to remove."),
        placeholder="1.5",
        required=False,
    )


def winner_total(count: int) -> Text:
    """Say how many choices win, such as "3 winners"."""
    return tr(t"""
        poll-winner-total = {{ {count} ->
            [one] 1 winner
           *[other] {count} winners
        }}
        """)


type ResolveOptions = Callable[[tuple[str, ...]], Awaitable[VoteMenu]]
type PublishPoll = Callable[[PollDraft, VoteMenu, int], Awaitable[None]]


class PollComposer(Screen[None]):
    """Edit a poll above the card it will post, then post it.

    Call `revise` before showing the screen so the first render has a preview.
    """

    policy = ResponseSpec(
        timeout=3600,  # Long enough to renew: a private message can only be edited for 15 minutes.
        expiry=RenewEphemeral(),
        live_updates=True,
        session=SessionSpec("poll-composer", scope=ScopeKind.USER_GUILD),
    )

    draft: PollDraft = ui.state(PollDraft())
    menu: VoteMenu | None = ui.state(None)
    """The draft's choices with their emojis, or None while they need fixing."""
    duration_seconds: int | None = ui.state(None)
    problem: Text | None = ui.state(None)
    shortened: bool = ui.state(False)
    """Whether the card will have to cut the description short."""
    posted: bool = ui.state(False)
    discarded: bool = ui.state(False)

    def __init__(
        self,
        resolve_options: ResolveOptions,
        publish: PublishPoll,
        *,
        author_discord_id: int,
        guild_id: int,
        channel_id: int,
        allow_network: bool = False,
    ) -> None:
        self._resolve_options = resolve_options
        self._publish = publish
        self._author_discord_id = author_discord_id
        self._guild_id = guild_id
        self._channel_id = channel_id
        self._allow_network = allow_network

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
        try:
            self.duration_seconds = parse_poll_duration(draft.duration)
            menu = await self._resolve_options(parse_poll_choices(draft.choices))
        except InvalidVoteConfigurationError as error:
            self.problem = Text(error.message)
            return
        fit = CardFit.of(self._drafted(draft, menu, self.duration_seconds))
        self.shortened = fit is CardFit.SHORTENED
        if fit is CardFit.TOO_LONG:
            self.problem = CARD_TOO_LONG
            return
        self.menu = menu
        if (winners := draft.winner_count) >= (count := len(menu.options)):
            self.problem = tr(
                t"poll-winners-too-many = {winners} winners is too many for {count} choices. Pick fewer winners or add choices."
            )

    def _drafted(self, draft: PollDraft, menu: VoteMenu, duration_seconds: int) -> VoteSessionSnapshot:
        """The session this draft would create, for measuring its card."""
        now = Instant.now()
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
                self._guild_id,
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
            await self._publish(self.draft, self.menu, self.duration_seconds)
        except InvalidVoteConfigurationError as error:
            self.problem = Text(error.message)
        else:
            self.posted = True

    def posted_notice(self) -> ui.semantic.Status:
        """Confirm the poll. A worker sends its card, so there is no message to link yet."""
        channel = mention(self._channel_id, kind="channel")
        return ui.status(
            tr(t"poll-posted = Posting your poll in {channel}."),
            tone=ui.Tone.SUCCESS,
        )

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        if self.posted:
            return (self.posted_notice(),)
        if self.discarded:
            return (ui.status(tr(t"poll-discarded = Poll discarded.")),)
        started = bool(self.draft.question)
        edit = ui.form_trigger(
            tr(t"poll-compose-edit = Edit") if started else tr(t"poll-compose-write = Write poll"),
            self.draft.form(),
            on_submit=self._edited,
            tone=ui.Tone.NEUTRAL if self.ready else ui.Tone.INFO,
        )
        weights = ui.form_trigger(
            tr(t"poll-compose-weights = Role weights"),
            _RoleWeightForm().spec(),
            on_submit=self._weight_edited,
        )
        post = ui.action(
            tr(t"poll-compose-post = Post poll"),
            self._post,
            tone=ui.Tone.SUCCESS,
            available=self.ready,
        )
        multiple = ui.toggle(
            tr(t"poll-compose-multiple = Multiple choice"),
            on=self.draft.multiple_choice,
            on_change=self._multiple_changed,
        )
        scope = ui.choices(
            *(ui.choice(label, key=value.value) for value, label in SCOPE_CHOICES),
            selection=(self.draft.scope.value,),
            on_change=self._scope_changed,
        )
        discard = ui.action(tr(t"bot-voting-poll-wizard-cancel = Cancel"), self._discard)
        return (
            ui.heading(tr(t"poll-compose-title = New poll")),
            *((ui.status(self.problem, tone=ui.Tone.DANGER),) if self.problem is not None else ()),
            *((ui.status(CARD_SHORTENED, tone=ui.Tone.WARNING),) if self.shortened else ()),
            *(self._preview() if started else ()),
            *(self._winners() if started else ()),
            *((scope,) if started and self._allow_network else ()),
            # The control that moves the author forward leads the row.
            ui.action_row(
                *((post, edit) if self.ready else (edit, post)),
                *((multiple,) if started else ()),
                *((weights,) if started and self.draft.scope is PollScope.GUILD else ()),
                discard,
            ),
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
                placeholder=tr(t"poll-compose-winners = How many choices win"),
            ),
        )

    def _preview(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        draft = self.draft
        body: list[ui.LayoutNode[ComponentsV2Target, Request]] = []
        if self.duration_seconds is not None:
            body.append(poll_deadline(Instant.now().add(seconds=self.duration_seconds)))
        body.append(
            voting_instructions(
                draft.visibility, multiple_choice=draft.multiple_choice, winner_count=draft.winner_count
            )
        )
        if self.menu is not None:
            rows = self.menu.rows()
            body.insert(0, poll_choices((option.id, option.label or option.id, alias.emoji) for option, alias in rows))
        if draft.scope is PollScope.GUILD and (weights := poll_weights(draft.role_weights)) is not None:
            body.append(weights)
        notes = [
            tr(
                t"poll-compose-final = After posting, you can still edit the question, description and closing time, but not the choices."
            )
        ]
        if draft.scope is PollScope.NETWORK:
            notes.insert(0, tr(t"poll-compose-network = This also posts in every server's vote channel."))
        card = poll_card(draft.question, draft.description, self._author_discord_id, None, *body)
        return (card, *map(ui.note, notes))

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
                weights += (RoleWeight(self._guild_id, VoteKind.GENERIC, role_id, form.multiplier),)
            except InvalidVoteConfigurationError:
                await event.notice(
                    tr(t"settings-vote-multiplier-invalid = A vote multiplier must be a positive number, such as 1.5.")
                )
                return
        await self.revise(replace(self.draft, role_weights=weights))

    async def _post(self, event: PressEvent) -> None:
        await self.post()
        if self.posted:
            self.complete(event, None)

    async def _discard(self, event: PressEvent) -> None:
        self.discarded = True
        self.cancel(event)
