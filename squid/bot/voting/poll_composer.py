"""Compose a poll beside a preview of the card it will post."""

import csv
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast, override

import discord
import regex
from whenever import Instant

import squid_ui as ui
from squid.bot.ui import tr
from squid.bot.voting.poll_display import poll_card, poll_choices, poll_deadline, poll_weights, voting_instructions
from squid.core.voting.domain import (
    MAX_POLL_DURATION_SECONDS,
    MIN_POLL_DURATION_SECONDS,
    PollScope,
    RoleWeight,
    VoteAlias,
    VoteChoice,
    VoteKind,
    VoteMenu,
    VoteOption,
    VoteVisibility,
)
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid_i18n import Text, md_tr, mention
from squid_ui.ext.discord import PressEvent, RenewEphemeral, Request, ResponseSpec, ScopeKind, Screen, SessionSpec
from squid_ui.ext.discord.form_fields import EntityField
from squid_ui.ext.discord.target_types import ComponentsV2Target

_DURATION = re.compile(r"(\d+)\s*(days?|d|hours?|h|minutes?|mins?|m|seconds?|secs?|s)", re.IGNORECASE)
_DURATION_UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1}

_LEADING_EMOJI = regex.compile(
    r"<a?:\w+:\d+>"
    r"|[0-9#*]\uFE0F?\u20E3"
    r"|\p{Regional_Indicator}{2}"
    r"|(?:\p{Emoji_Presentation}|\p{Emoji}\uFE0F)[\p{Emoji_Modifier}\uFE0F]?(?:\u200D\p{Emoji}[\p{Emoji_Modifier}\uFE0F]*)*"
)
"""A custom or Unicode emoji. Characters that display as text by default, such as © or 2, do not count."""

DEFAULT_POLL_CHOICES = "👍 Yes\n👎 No"

VISIBILITY_CHOICES: tuple[tuple[VoteVisibility, Text, Text], ...] = (
    (
        VoteVisibility.ANONYMOUS_LIVE,
        tr(t"poll-results-live-anonymous = Live, votes are anonymous"),
        tr(t"poll-results-live-anonymous-help = Everyone sees the totals, but not who voted for what."),
    ),
    (
        VoteVisibility.VISIBLE_LIVE,
        tr(t"poll-results-live-names = Live, voters are named"),
        tr(t"poll-results-live-names-help = Everyone sees the totals and who voted for what."),
    ),
    (
        VoteVisibility.ANONYMOUS_HIDDEN,
        tr(t"poll-results-hidden = Hidden until the poll closes"),
        tr(t"poll-results-hidden-help = Totals appear at the end. Votes are anonymous."),
    ),
)

SCOPE_CHOICES: tuple[tuple[PollScope, Text, Text], ...] = (
    (
        PollScope.GUILD,
        tr(t"poll-where-channel = This channel"),
        tr(t"poll-where-channel-help = Only members of this server can vote."),
    ),
    (
        PollScope.NETWORK,
        tr(t"poll-where-every-server = Every server"),
        tr(t"poll-where-every-server-help = Also post in every server's vote channel."),
    ),
)


def parse_poll_duration(value: str) -> int:
    """Parse durations such as `2h15m` or `2 days 3 hours`, in seconds."""
    value = value.strip()
    seconds = 0
    end = 0
    for match in _DURATION.finditer(value):
        if value[end : match.start()].strip():
            break
        seconds += int(match.group(1)) * _DURATION_UNITS[match.group(2)[0].lower()]
        end = match.end()
    if not value or end != len(value):
        raise InvalidVoteConfigurationError(
            md_tr(t"poll-duration-format = Write the voting time like `30m`, `2h15m` or `2 days`.")
        )
    if not MIN_POLL_DURATION_SECONDS <= seconds <= MAX_POLL_DURATION_SECONDS:
        raise InvalidVoteConfigurationError(
            tr(t"poll-setup-duration-out-of-range = Voting must last between 1 minute and 30 days.")
        )
    return seconds


def _format_duration(seconds: int) -> str:
    """Write a duration the way `parse_poll_duration` reads it, such as `2h15m`."""
    parts = []
    for suffix, unit in _DURATION_UNITS.items():
        count, seconds = divmod(seconds, unit)
        if count:
            parts.append(f"{count}{suffix}")
    return "".join(parts)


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


@dataclass(frozen=True, slots=True)
class PollDraft:
    """What the author wrote. The choices are kept as typed, even when they do not parse."""

    question: str = ""
    choices: str = DEFAULT_POLL_CHOICES
    visibility: VoteVisibility = VoteVisibility.ANONYMOUS_LIVE
    duration_seconds: int = 24 * 3600
    scope: PollScope = PollScope.GUILD
    role_weights: tuple[RoleWeight, ...] = ()
    """Starts as the server's defaults. A network poll ignores it."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "question", self.question.replace("\\n", "\n").strip())

    def form(self, *, allow_network: bool) -> ui.forms.FormSpec[Request[Any, Any]]:
        """Describe the poll's one form, filled in with this draft."""
        try:
            choices = "\n".join(parse_poll_choices(self.choices))
        except InvalidVoteConfigurationError:
            choices = self.choices
        fields: list[ui.forms.FormField[Any, Any]] = [
            ui.forms.TextAreaField(
                key="question",
                label=tr(t"bot-voting-poll-wizard-question = Question"),
                maximum=300,
            ),
            ui.forms.TextAreaField(
                key="choices",
                label=tr(t"poll-form-choices = Choices, one per line"),
                description=tr(
                    t"poll-form-choices-help = 2 to 10. Start a line with an emoji to vote with that emoji."
                ),
                placeholder="🔴 Red\n🔵 Blue",
                maximum=1000,
            ),
            ui.forms.DurationField(
                key="duration",
                label=tr(t"poll-form-duration = Voting time"),
                description=tr(t"poll-form-duration-help = For example 30m, 2h15m or 2 days. At most 30 days."),
                parser=parse_poll_duration,
            ),
            ui.forms.ChoiceField(
                key="visibility",
                label=tr(t"poll-form-results = Results"),
                options=tuple(
                    ui.forms.ChoiceOption(value.value, label, value, description)
                    for value, label, description in VISIBILITY_CHOICES
                ),
            ),
        ]
        if allow_network:
            fields.append(
                ui.forms.ChoiceField(
                    key="scope",
                    label=tr(t"poll-form-where = Post in"),
                    options=tuple(
                        ui.forms.ChoiceOption(value.value, label, value, description)
                        for value, label, description in SCOPE_CHOICES
                    ),
                )
            )
        prefill = {
            "question": self.question,
            "choices": choices,
            "duration": _format_duration(self.duration_seconds),
            "visibility": self.visibility,
        }
        if allow_network:
            prefill["scope"] = self.scope
        return ui.forms.FormSpec[Request[Any, Any]](tr(t"poll-form-title = Your poll"), tuple(fields), prefill=prefill)


class _RoleWeightForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"poll-weight-form-title = Role weights")

    role = EntityField(label=tr(t"starboard-role = Role"), entity_type=ui.entity.EntityType.ROLE)
    multiplier = ui.forms.FloatField(
        label=tr(t"poll-weight-form-multiplier = Votes count this many times"),
        description=tr(t"poll-weight-form-help = For example 2 or 0.5. Leave empty to remove the role's weight."),
        required=False,
    )


type ResolveOptions = Callable[[tuple[str, ...]], Awaitable[VoteMenu]]
type PublishPoll = Callable[[PollDraft, VoteMenu], Awaitable[None]]


class PollComposer(Screen[None]):
    """Edit a poll above the card it will post, then post it.

    Call `revise` before showing the screen so the first render has a preview.
    """

    policy = ResponseSpec(
        timeout=900,
        expiry=RenewEphemeral(),
        live_updates=True,
        session=SessionSpec("poll-composer", scope=ScopeKind.USER_GUILD),
    )

    draft: PollDraft = ui.state(PollDraft())
    menu: VoteMenu | None = ui.state(None)
    """The draft's choices with their emojis, or None while they need fixing."""
    problem: Text | None = ui.state(None)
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
        return bool(self.draft.question) and self.menu is not None

    async def revise(self, draft: PollDraft) -> None:
        """Replace the draft, keeping what was typed even when it has a problem."""
        self.draft = draft
        self.menu = None
        self.problem = None
        try:
            self.menu = await self._resolve_options(parse_poll_choices(draft.choices))
        except InvalidVoteConfigurationError as error:
            self.problem = Text(error.message)

    async def post(self) -> None:
        """Publish the poll, or keep the draft open and say what is in the way."""
        assert self.menu is not None
        self.problem = None
        try:
            await self._publish(self.draft, self.menu)
        except InvalidVoteConfigurationError as error:
            self.problem = Text(error.message)
        else:
            self.posted = True

    def posted_notice(self) -> ui.semantic.Status:
        """Confirm the poll. A worker sends its card, so there is no message to link yet."""
        channel = mention(self._channel_id, kind="channel")
        return ui.status(
            md_tr(t"poll-posted = Posting your poll in {channel}. To end it early, press **Close poll** under it."),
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
            self.draft.form(allow_network=self._allow_network),
            key="edit",
            on_submit=self._edited,
            tone=ui.Tone.NEUTRAL if self.ready else ui.Tone.INFO,
        )
        weights = ui.form_trigger(
            tr(t"poll-compose-weights = Role weights"),
            _RoleWeightForm().spec(),
            key="weights",
            on_submit=self._weight_edited,
        )
        post = ui.action(
            tr(t"poll-compose-post = Post poll"),
            self._post,
            key="post",
            tone=ui.Tone.SUCCESS,
            available=self.ready,
        )
        discard = ui.action(tr(t"bot-voting-poll-wizard-cancel = Cancel"), self._discard, key="cancel")
        return (
            ui.heading(tr(t"poll-compose-title = New poll")),
            *((ui.status(self.problem, tone=ui.Tone.DANGER),) if self.problem is not None else ()),
            *(
                self._preview()
                if started
                else (ui.paragraph(tr(t"poll-compose-intro = Ask a question. People vote by reacting to it.")),)
            ),
            # The control that moves the author forward leads the row.
            ui.action_row(
                *((post, edit) if self.ready else (edit, post)),
                *((weights,) if started and self.draft.scope is PollScope.GUILD else ()),
                discard,
                key="poll.actions",
            ),
        )

    def _preview(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        draft = self.draft
        body: list[ui.LayoutNode[ComponentsV2Target, Request]] = [
            poll_deadline(Instant.now().add(seconds=draft.duration_seconds)),
            voting_instructions(draft.visibility),
        ]
        if self.menu is not None:
            rows = self.menu.rows()
            body.insert(0, poll_choices((option.id, option.label or option.id, alias.emoji) for option, alias in rows))
        if draft.scope is PollScope.GUILD and (weights := poll_weights(draft.role_weights)) is not None:
            body.append(weights)
        notes = [tr(t"poll-compose-final = Only you can see this preview. You can't edit a poll after posting it.")]
        if draft.scope is PollScope.NETWORK:
            notes.insert(0, tr(t"poll-compose-network = This also posts in every server's vote channel."))
        return (poll_card(draft.question, self._author_discord_id, *body), *map(ui.note, notes))

    async def _edited(self, event: ui.SubmitEvent[Request]) -> None:
        values = event.values
        await self.revise(
            replace(
                self.draft,
                question=cast(str, values["question"]),
                choices=cast(str, values["choices"]),
                visibility=cast(VoteVisibility, values["visibility"]),
                duration_seconds=cast(int, values["duration"]),
                scope=cast(PollScope, values.get("scope", PollScope.GUILD)),
            )
        )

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
        self.draft = replace(self.draft, role_weights=weights)

    async def _post(self, event: PressEvent) -> None:
        await self.post()
        if self.posted:
            self.complete(event, None)

    async def _discard(self, event: PressEvent) -> None:
        self.discarded = True
        self.cancel(event)
