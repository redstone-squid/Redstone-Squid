"""Read measurements from source messages, and quote the messages in a build's description."""

import logging
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from html import unescape

from squid.core.builds.domain import parse_time_string
from squid.core.builds.domain.spec import MAX_REPORTED_VOLUME

logger = logging.getLogger(__name__)

_PAIR_UNIT = r"(?:seconds?|secs?|minutes?|mins?|ms|s|[gr]t)"
_PAIR_DURATION = rf"(?:instant(?:ly|aneous)?|(?:\d+(?:\.\d+)?|\.\d+)(?:[ \t]*{_PAIR_UNIT})?)"
_SHARED_UNIT = re.compile(rf"(?<=[\d \t]){_PAIR_UNIT}$", re.IGNORECASE)
_TIMING_PAIR = re.compile(
    rf"(?<![\w./])(?P<first>{_PAIR_DURATION})[ \t]*/[ \t]*(?P<second>{_PAIR_DURATION})(?![\w./])", re.IGNORECASE
)
_TIMING_CONTEXT = re.compile(
    r"\b(?:open(?:ing)?|clos(?:e|es|ing)|extension|retraction|seamless|reset|clockable|speed|instant)\b", re.IGNORECASE
)
_SOURCE_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})
_SOURCE_EMPHASIS = re.compile(r"(?<!\\)(?P<marker>\*\*|__)(?P<body>\S(?:.*?\S)?)(?<!\\)(?P=marker)")
_SOURCE_OUTDATED = re.compile(r"^[\s*_]*(\[OUTDATED\]|\(OUTDATED\))", re.IGNORECASE)
_APPROXIMATION = re.compile(r"^(?:[~≈]|(?:about|around|roughly|approx(?:imately)?)\b\.?)\s*", re.IGNORECASE)
_REPORTED_VOLUME = re.compile(
    r"([0-9]{1,16}|[0-9]{1,3}(?:,[0-9]{3}){1,5})(?:\s*(?:(?:cubic\s+)?blocks?|b[³3]|blocks?[³3]))?",
    re.IGNORECASE,
)


def is_approximate(text: str | None) -> bool:
    """Whether a measurement starts with a marker such as `~` or "about"."""
    return _APPROXIMATION.match((text or "").strip()) is not None


def read_ticks(value: str | None) -> int | None:
    """Read instant measurements and numeric op/cl shorthand without interpreting other prose."""
    if value is None:
        return None
    normalized = _APPROXIMATION.sub("", value.strip().casefold(), count=1)
    if re.fullmatch(
        r"(?:insta|instant|instantly|instantaneous)(?:\s+(?:open|opening|close|closing|extension|retraction))?",
        normalized,
    ):
        return 0
    # Discord titles sometimes attach an edge label to a bare duration in seconds.
    if match := re.fullmatch(r"([~≈]?\s*(?:\d+(?:\.\d+)?|\.\d+))\s*(?:op|cl)", normalized):
        return parse_time_string(match[1])
    return parse_time_string(normalized)


def read_volume(text: str | None) -> int | None:
    """Read a block count such as "~1,200 blocks", or None for prose, formulas and out-of-range counts."""
    match = _REPORTED_VOLUME.fullmatch(_APPROXIMATION.sub("", (text or "").strip(), count=1))
    if match is None:
        return None
    volume = int(match[1].replace(",", ""))
    return volume if 0 < volume <= MAX_REPORTED_VOLUME else None


@dataclass(slots=True)
class SourceNotes:
    """Excerpts of a build's source messages, in the order its description lists them."""

    sources: Mapping[int, str]
    """Message text by ID, with whitespace collapsed."""
    lines: list[str] = field(default_factory=list)

    def quote(self, text: str, message_id: int) -> None:
        """Add the passage of a message that `text` repeats, discarding text the message does not contain."""
        excerpt = _source_excerpt(text, self.sources.get(message_id, ""))
        if excerpt is None:
            logger.warning("Discarded unsupported author note for message %s", message_id)
        elif excerpt not in self.lines:
            self.lines.append(excerpt)

    def mention(self, excerpt: str) -> None:
        """Add `excerpt` unless an earlier line already contains it."""
        if not any(excerpt in line for line in self.lines):
            self.lines.append(excerpt)

    def recover_omissions(self, content: str, *, display_name: str | None, ticks: Counter[int]) -> None:
        """Add the outdated marker and unlabelled timing pairs of `content` that inference left out.

        `ticks` counts the durations the build's timing fields already hold.
        """
        if match := _SOURCE_OUTDATED.match(content):
            marker = match[1]
            if not any(marker.casefold() in text.casefold() for text in (*self.lines, display_name or "")):
                self.lines.append(marker)
        for line in content.splitlines():
            if _TIMING_CONTEXT.search(line) is None:
                continue
            for pair in _TIMING_PAIR.finditer(line):
                first, second = pair["first"], pair["second"]
                if first[-1].isdigit() and (unit := _SHARED_UNIT.search(second)):
                    # "5/7gt" states both durations in game ticks.
                    first += unit[0]
                pair_ticks = Counter(value for side in (first, second) if (value := read_ticks(side)) is not None)
                if pair_ticks.total() == 2 and pair_ticks <= ticks:
                    continue
                self.mention(" ".join(pair[0].split()))


def _without_source_emphasis(text: str) -> tuple[str, list[int]]:
    """Remove paired emphasis markers while retaining each character's source position."""
    skipped: set[int] = set()
    for match in _SOURCE_EMPHASIS.finditer(text):
        skipped.update(range(match.start(), match.start("body")))
        skipped.update(range(match.end("body"), match.end()))
    positions = [index for index in range(len(text)) if index not in skipped]
    return "".join(text[index] for index in positions), positions


def _source_excerpt(text: str, source: str) -> str | None:
    """Recover an original source span after escaping, quote-style, or paired emphasis changes."""
    excerpt = " ".join(text.split())
    for candidate in (excerpt, " ".join(unescape(text).split())):
        if not candidate:
            continue
        if candidate in source:
            return candidate
        start = source.translate(_SOURCE_QUOTES).find(candidate.translate(_SOURCE_QUOTES))
        if start >= 0:
            # Quote folding preserves character positions; publish the source's original punctuation.
            return source[start : start + len(candidate)]
        plain_source, positions = _without_source_emphasis(source)
        plain_candidate, _ = _without_source_emphasis(candidate)
        if not plain_candidate:
            continue
        start = plain_source.translate(_SOURCE_QUOTES).find(plain_candidate.translate(_SOURCE_QUOTES))
        if start >= 0:
            return source[positions[start] : positions[start + len(plain_candidate) - 1] + 1]
    return None
