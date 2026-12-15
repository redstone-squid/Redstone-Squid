"""Show host-computed counts per option, such as the votes in a poll."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from squid_ui.authoring.semantic import LayoutNode, Stack
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import Text, TextLike, emoji_text, strong
from squid_ui.factories import bullet, bullets, choice, choices, progress, routed_choices, stack
from squid_ui.interactions import ChoiceEvent
from squid_ui.target_types import RenderTarget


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
        if self.count < 0:
            message = "tally option count must not be negative"
            raise ValueError(message)

    def line(self, chrome: Chrome) -> Text:
        """The option's label and count, in bold when it is the reader's own vote."""
        label = strong(self.label) if self.mine else self.label
        result = Text(chrome.tally_option(label, self.count))
        return Text(t"{emoji_text(self.emoji)} {result}") if self.emoji is not None else result


def tally[ContextT = object](
    options: Sequence[TallyOption],
    *,
    key: str,
    on_vote: Callable[[ChoiceEvent[ContextT]], Awaitable[None]] | None = None,
    route_id: str | None = None,
    total: int | None = None,
    show_bars: bool = True,
    chrome: Chrome = default_chrome,
) -> Stack[RenderTarget, ContextT]:
    """Show one count per option, such as votes for each build in a poll.

    ``on_vote`` receives the reader's whole new selection, so a withdrawn vote arrives as
    an empty ``selected``.
    """
    if not options:
        message = "widgets.tally() needs at least one option"
        raise ValueError(message)
    keys = {option.key for option in options}
    if len(keys) != len(options):
        message = "tally option keys must be unique"
        raise ValueError(message)
    if on_vote is not None and route_id is not None:
        message = "widgets.tally() takes on_vote or route_id, not both"
        raise ValueError(message)
    resolved_total = sum(option.count for option in options) if total is None else total
    if resolved_total < 0 or any(option.count > resolved_total for option in options):
        message = "tally total must be non-negative and at least every option count"
        raise ValueError(message)

    bars: tuple[LayoutNode, ...] = (
        tuple(progress(option.count, label=option.label, maximum=max(1, resolved_total)) for option in options)
        if show_bars
        else ()
    )
    entries = tuple(choice(option.line(chrome), key=option.key) for option in options)
    if on_vote is not None:
        control: LayoutNode[RenderTarget, ContextT] = choices(
            *entries,
            key=key,
            selection=tuple(option.key for option in options if option.mine),
            on_change=on_vote,
        )
    elif route_id is not None:
        control = routed_choices(*entries, route_id=route_id, key=key)
    else:
        control = bullets(
            *(bullet(option.line(chrome), key=option.key) for option in options),
            key=f"{key}.options",
        )
    return stack(*bars, control)
