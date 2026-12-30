"""Lines describing door records that cover many sizes."""

from collections.abc import Callable

import squid_ui as ui
from squid.bot.catalogue.build_label import build_reference
from squid.bot.catalogue.build_records import HOLDER_LIMIT
from squid.bot.ui import tr
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.records.domain.regions.spans import OpeningSpan, SpanShape
from squid.core.search.application.results import MultiSizeSearchHit
from squid_i18n import Text

_LISTED_SIZES = 4
"""The most sizes of a stepped range to write out before shortening it."""


def span_lines(hit: MultiSizeSearchHit) -> tuple[Text, ...]:
    """Show each range of sizes with the build that wins it and its volume."""
    lines: list[Text] = []
    for found in hit.ranges:
        sizes = _opening_text(hit.opening) if hit.opening else region_text(found.region, hit.span)
        names = [build_reference(holder) for holder in found.holders[:HOLDER_LIMIT]]
        winner = Text.join(", ", names) if names else tr(t"record-span-no-holder = No public record-holding build")
        line = tr(t"record-span-range = {sizes}: {winner}")
        if found.volume is not None:
            minimum, maximum = found.volume.minimum, found.volume.maximum
            if maximum is None:
                line += tr(t"record-span-volume-from = , {minimum} blocks and up")
            elif maximum == minimum:
                volume = minimum
                line += tr(t"record-span-volume = , {volume} blocks")
            else:
                line += tr(t"record-span-volume-between = , {minimum} to {maximum} blocks")
        lines.append(line)
    if hit.opening and not hit.ranges:
        sizes = _opening_text(hit.opening)
        lines.append(tr(t"record-span-none = {sizes}: no known door"))
    if hit.remaining_ranges:
        remaining = hit.remaining_ranges
        lines.append(
            tr(
                t"""
                record-span-more = {{ $remaining ->
                    [one] {remaining} more range
                   *[other] {remaining} more ranges
                }}
                """
            )
        )
    return tuple(lines)


def region_text(region: DoorWinningRegion, span: OpeningSpan) -> ui.TextLike:
    """Name a region in the sizes its span leaves open, as the website does.

    Regions whose width and height depend on each other are only written out on the website.
    """
    width, height, _ = region.domain.origin
    steps = region.domain.steps

    def sizes(axis: int, unit: Callable[[str], Text]) -> Text:
        step = next((step for step in steps if step.delta[axis]), None)
        first = region.domain.origin[axis]
        return _sizes(first, step.delta[axis] if step else 1, step.last if step else 0, unit)

    match span.shape:
        case SpanShape.HEIGHT:
            return sizes(0, _wide)
        case SpanShape.WIDTH:
            return sizes(1, _high)
        case SpanShape.SQUARE:
            return sizes(0, _square)
        case SpanShape.ANY:
            if not steps:
                return _opening_text((width, height, span.depth))
            moved = [axis for step in steps for axis, change in enumerate(step.delta) if change]
            if len(moved) != len(set(moved)) or len(moved) != len(steps) or region.conditions:
                return tr(t"record-span-some = Some sizes")
            return Text.join(" · ", (sizes(0, _wide), sizes(1, _high)))


def _sizes(first: int, step: int, last: int | None, unit: Callable[[str], Text]) -> Text:
    if last == 0:
        return unit(str(first))
    if step == 1:
        if last is None:
            size = unit(str(first))
            return tr(t"record-span-from = {size} and up")
        start, end = str(first), str(first + last)
        return unit(tr(t"record-span-between = {start} to {end}").resolve())
    listed = last + 1 if last is not None and last < _LISTED_SIZES else _LISTED_SIZES - 1
    written = [str(first + index * step) for index in range(listed)]
    if last is None:
        written.append("…")
    elif last >= _LISTED_SIZES:
        written += ["…", str(first + last * step)]
    return unit(", ".join(written))


def _wide(size: str) -> Text:
    return tr(t"record-span-wide = {size} wide")


def _high(size: str) -> Text:
    return tr(t"record-span-high = {size} high")


def _square(size: str) -> Text:
    return tr(t"record-span-square = {size} square")


def _opening_text(opening: tuple[int, int, int]) -> str:
    width, height, depth = opening
    return "\N{MULTIPLICATION SIGN}".join(map(str, opening if depth != 1 else (width, height)))
