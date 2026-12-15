"""Show host-computed counts per option, such as the votes in a poll."""

from collections.abc import Sequence
from dataclasses import dataclass

from squid_ui.authoring.semantic import Stack
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import Text, TextLike, emoji_text
from squid_ui.factories import bullet, bullets, choice, choices, paragraph, progress, routed_choices, stack
from squid_ui.interactions import ChoiceEvent
from squid_ui.interactions.commands import CommandLike
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._content import require_key


@dataclass(frozen=True, slots=True)
class TallyOption:
    """One option and its host-computed count."""

    key: str
    label: TextLike
    count: int
    mine: bool = False
    emoji: str | None = None

    def __post_init__(self) -> None:
        if not self.key:
            message = "tally option key must not be empty"
            raise ValueError(message)
        if type(self.count) is not int or self.count < 0:
            message = "tally option count must be a non-negative integer"
            raise ValueError(message)

    def line(self, chrome: Chrome) -> Text:
        result = Text(chrome.tally_option(self.label, self.count))
        if self.mine:
            result = Text(t"{result} · {chrome.selected}")
        return Text(t"{emoji_text(self.emoji)} {result}") if self.emoji is not None else result


def tally[ContextT = object](
    options: Sequence[TallyOption],
    *,
    key: str,
    on_vote: CommandLike[ChoiceEvent[ContextT]] | None = None,
    route_id: str | None = None,
    maximum: int = 1,
    total: int | None = None,
    show_bars: bool = True,
    chrome: Chrome = default_chrome,
) -> Stack[RenderTarget, ContextT]:
    """Show one count per option, such as votes for each build in a poll.

    Mounted pickers open at the first vote and preserve votes on other pages.
    Routed tallies must fit one menu. Optional bars show shares of votes.
    Pass ``total`` to display turnout and measure each share against that
    many voters, including when a voter can pick multiple options.
    """
    require_key(key, name="tally.key")
    if not options:
        message = "Provide at least one option"
        raise ValueError(message)
    keys = {option.key for option in options}
    if len(keys) != len(options):
        message = "Option keys must be unique"
        raise ValueError(message)
    if on_vote is not None and route_id is not None:
        message = "Specify at most one of on_vote or route_id"
        raise ValueError(message)
    resolved_total = sum(option.count for option in options) if total is None else total
    if type(resolved_total) is not int or any(option.count > resolved_total for option in options):
        message = "total must be an integer and at least every option count"
        raise ValueError(message)

    turnout = paragraph(chrome.tally_voters(total)) if total is not None else None
    bars = None
    if show_bars and resolved_total:
        bars = stack(
            *(progress(option.count, label=option.label, maximum=resolved_total) for option in options)
        ).optional()
    lines = bullets(*(bullet(option.line(chrome), key=option.key) for option in options), key=f"{key}.options")
    if on_vote is None and route_id is None:
        return stack(turnout, bars, lines)
    selected = tuple(option.key for option in options if option.mine)
    if type(maximum) is not int or not 1 <= maximum <= len(options) or len(selected) > maximum:
        message = "maximum must allow the reader's votes and be between 1 and the number of options"
        raise ValueError(message)
    # Keep counts visible when the picker is closed. Native option limits
    # then apply only to the labels supplied by the caller.
    entries = tuple(choice(option.label, key=option.key) for option in options)
    placeholder = chrome.multi_choice_select_options
    if on_vote is not None:
        picker = choices(
            *entries,
            key=key,
            selection=selected,
            minimum=0,
            maximum=maximum,
            on_change=on_vote,
            placeholder=placeholder,
        )
        return stack(turnout, bars, picker.windowed(lines, initial=selected[0] if selected else None))
    assert route_id is not None
    menu = routed_choices(
        *entries, route_id=route_id, key=key, selected=selected, minimum=0, maximum=maximum, placeholder=placeholder
    )
    return stack(turnout, bars, lines, menu)
