"""Resolve source-referenced text, preserving provenance through composition."""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import groupby
from operator import itemgetter
from sys import maxsize
from typing import Literal

from wcwidth import grapheme_boundary_before, iter_graphemes

from squid_i18n import tree
from squid_ui.authoring.presentations import SemanticRef, Shortening, TextPresentation
from squid_ui.content.text import Localization, Text
from squid_ui.errors import LayoutInvariantError
from squid_ui.planning.semantic_correspondence import CheckedAlternative, source_text


@dataclass(frozen=True, slots=True)
class ResolvedFragment:
    source: SemanticRef | None
    nodes: tuple[tree.Node, ...]
    source_start: int
    source_end: int
    source_length: int

    @property
    def removed_chars(self) -> int:
        return self.source_length - (self.source_end - self.source_start)


@dataclass(frozen=True, slots=True)
class ResolvedText:
    presentation: SemanticRef
    fragments: tuple[ResolvedFragment, ...]

    @property
    def nodes(self) -> tuple[tree.Node, ...]:
        return tuple(node for fragment in self.fragments for node in fragment.nodes)


@dataclass(frozen=True, slots=True)
class UnsupportedText:
    """This candidate needs an inline transformation the core cannot yet preserve."""

    source: SemanticRef
    feature: str
    operation: Literal["shorten"] = "shorten"


_SHORTENABLE = frozenset(
    {
        "text",
        "source",
        "escape",
        "sequence",
        "strong",
        "em",
        "u",
        "colored",
        "subtext",
        "s",
        "spoiler",
        "code_inline",
        "softbreak",
        "hardbreak",
        "linebreak",
        "link",
    }
)
_SUPPORTED = _SHORTENABLE | {"mention", "command", "emoji", "timestamp", "discord_markup"}


def _unsupported(nodes: tuple[tree.Node, ...]) -> str | None:
    for node in nodes:
        if node.kind not in _SUPPORTED:
            return node.kind
        if found := _unsupported(node.children):
            return found
    return None


def _segments(nodes: tuple[tree.Node, ...], limit: int, *, reverse: bool) -> Iterator[tuple[str, tuple[range, ...]]]:
    """Yield visible text runs with entity spans counted from the requested edge.

    A grapheme can cross a style or entity boundary. Only separate neighboring
    leaves when their touching characters guarantee a break.
    """

    def leaves(items: tuple[tree.Node, ...]) -> Iterator[tree.Node]:
        for node in reversed(items) if reverse else items:
            if node.children and node.kind in _SHORTENABLE:
                yield from leaves(node.children)
            else:
                yield node

    pending: list[str] = []
    entities: list[range] = []
    length = 0
    for node in leaves(nodes):
        text = tree.plain(node)
        if not text:
            continue
        if pending:
            left, right = (text[-1], pending[-1][0]) if reverse else (pending[-1][-1], text[0])
            if left.isascii() and right.isascii() and (left != "\r" or right != "\n"):
                yield "".join(reversed(pending) if reverse else pending), tuple(entities)
                pending.clear()
                entities.clear()
                length = 0
        limit -= len(text)
        clipped = limit < 0 and (not reverse or text.isascii())
        if clipped:
            # Keep one extra character to settle a possible break at the budget.
            # Non-ASCII tails can depend on arbitrarily long preceding context.
            count = max(1, len(text) + limit + 1)
            text = text[-count:] if reverse else text[:count]
        if node.kind not in _SHORTENABLE:
            entities.append(range(length, length + len(text)))
        length += len(text)
        pending.append(text)
        if clipped:
            break
    if pending:
        yield "".join(reversed(pending) if reverse else pending), tuple(entities)


def _respect_entities(widths: Iterator[int], entities: tuple[range, ...]) -> Iterator[int]:
    """Coalesce adjacent graphemes until the next cut is outside every entity."""
    spans = iter(entities)
    span = next(spans, None)
    previous = offset = 0
    for width in widths:
        offset += width
        while span is not None and offset >= span.stop:
            span = next(spans, None)
        if span is None or offset <= span.start:
            yield offset - previous
            previous = offset
        if span is None:
            yield from widths
            return


def text_cuts(nodes: tuple[tree.Node, ...], limit: int, keep: Literal["head", "tail"] = "head") -> Iterator[range]:
    """Yield runs of code-point lengths ending at whole graphemes and entities."""
    if limit <= 0:
        return
    offset = 0
    reverse = keep == "tail"
    for segment, entities in _segments(nodes, limit, reverse=reverse):
        remaining = limit - offset
        if entities and len(entities[0]) == len(segment):
            offset += len(segment)
            if offset <= limit:
                yield range(offset, offset + 1)
        elif segment.isascii() and "\r\n" not in segment:
            end = min(offset + len(segment), limit)
            yield range(offset + 1, end + 1)
            offset = end
        else:
            widths: Iterator[int]
            if reverse:
                # Find the first relevant cluster once. Repeated backward
                # searches can rescan the entire prefix for every character.
                start = (
                    grapheme_boundary_before(segment, len(segment) - remaining + 1) if remaining < len(segment) else 0
                )
                widths = reversed([len(cluster) for cluster in iter_graphemes(segment, start)])
            else:
                widths = map(len, iter_graphemes(segment))
            if entities:
                widths = _respect_entities(widths, entities)
            first = offset + 1
            for width in widths:
                if width > 1:
                    if first <= offset:
                        yield range(first, offset + 1)
                    first = offset + width
                offset += width
                if offset >= limit:
                    break
            if first <= offset <= limit:
                yield range(first, offset + 1)
        if len(segment) >= remaining:
            return


def retained_length(nodes: tuple[tree.Node, ...], limit: int, keep: Literal["head", "tail"]) -> int:
    return max((cuts[-1] for cuts in text_cuts(nodes, limit, keep)), default=0)


def _fragment_ends(nodes: tuple[tree.Node, ...], size: int) -> Iterator[int]:
    """Pack whole graphemes and entities into fragments, allowing oversized units."""
    start = previous = 0
    for cuts in text_cuts(nodes, maxsize):
        if cuts.start > start + size:
            if previous > start:
                start = previous
                yield start
            if cuts.start > start + size:
                start = cuts.start
                yield start
        while start + size < cuts.stop:
            start += size
            yield start
        previous = cuts[-1]
    if previous > start:
        yield previous


def text_fragments(nodes: tuple[tree.Node, ...], size: int) -> tuple[tuple[tree.Node, ...], ...]:
    """Split near the requested size, carrying open styles across fragment boundaries."""
    ends = _fragment_ends(nodes, max(1, size))
    boundary = next(ends, 0)
    fragment = offset = 0

    def parts(items: tuple[tree.Node, ...]) -> Iterator[tuple[int, tree.Node]]:
        nonlocal fragment, offset, boundary
        for node in items:
            if node.children and node.kind in _SHORTENABLE:
                for index, group in groupby(parts(node.children), key=itemgetter(0)):
                    children = tuple(child for _, child in group)
                    yield index, replace(node, children=children)
                continue
            length = len(tree.plain(node))
            start = 0
            while start < length:
                if offset == boundary:
                    fragment += 1
                    boundary = next(ends)
                end = min(length, start + boundary - offset)
                offset += end - start
                yield fragment, node if start == 0 and end == length else replace(node, content=node.content[start:end])
                start = end

    return tuple(tuple(node for _, node in group) for _, group in groupby(parts(nodes), key=itemgetter(0))) or (nodes,)


def join_text(left: tuple[tree.Node, ...], right: tuple[tree.Node, ...]) -> tuple[tree.Node, ...]:
    """Rejoin adjacent pieces without introducing literal Markdown between styles."""
    if not left or not right:
        return (*left, *right)
    a, b = left[-1], right[0]
    if a.kind in _SHORTENABLE and replace(a, children=(), content="") == replace(b, children=(), content=""):
        if a.children and b.children:
            merged = replace(a, children=join_text(a.children, b.children))
        elif a.kind in ("text", "code_inline"):
            merged = replace(a, content=a.content + b.content)
        else:
            return (*left, *right)
        return (*left[:-1], merged, *right[1:])
    return (*left, *right)


def slice_text(nodes: tuple[tree.Node, ...], start: int, end: int, *, from_end: bool = False) -> tuple[tree.Node, ...]:
    """Count visible code points from either edge and preserve the original order and styles."""
    result: list[tree.Node] = []
    offset = 0
    for node in reversed(nodes) if from_end else nodes:
        if offset >= end:
            break
        length = len(tree.plain(node))
        left, right = max(0, start - offset), min(length, end - offset)
        if left < right:
            if left == 0 and right == length:
                result.append(node)
            elif node.children:
                result.append(replace(node, children=slice_text(node.children, left, right, from_end=from_end)))
            else:
                if from_end:
                    left, right = length - right, length - left
                result.append(replace(node, content=node.content[left:right]))
        offset += length
    if from_end:
        result.reverse()
    return tuple(result)


def resolve_presentation_text[RenderTargetT, ContextT](
    checked: CheckedAlternative[RenderTargetT, ContextT],
    presentation: SemanticRef,
    *,
    localization: Localization,
) -> ResolvedText | UnsupportedText:
    """Resolve one checked presentation's fragments against its shared content.

    Shortening counts localized Unicode code points, excluding formatting syntax.
    Shortening preserves link destinations and stops at entity boundaries. Unsupported
    block structures return an unsupported candidate instead of being flattened.
    """
    presentation = checked.presentation.resolve(presentation)
    value = checked.presentation.units[presentation].value
    if not isinstance(value, TextPresentation):
        message = "text resolution requires a source-referenced TextPresentation"
        raise LayoutInvariantError(message)
    fragments: list[ResolvedFragment] = []
    for part in value.parts:
        if isinstance(part, SemanticRef | Shortening):
            reference = checked.source.resolve(part.source if isinstance(part, Shortening) else part)
            text = source_text(checked.source.units[reference].value)
        else:
            reference, text = None, part
        nodes = Text(text).document(localization).nodes
        length = sum(len(tree.plain(node)) for node in nodes)
        start, end = 0, length
        if isinstance(part, Shortening) and length > part.max_chars:
            if feature := _unsupported(nodes):
                return UnsupportedText(checked.source.resolve(part.source), feature)
            retained = retained_length(nodes, part.max_chars, part.keep)
            if part.keep == "head":
                end = retained
            else:
                start = length - retained
            nodes = slice_text(nodes, 0, retained, from_end=part.keep == "tail")
        fragments.append(ResolvedFragment(reference, nodes, start, end, length))
    return ResolvedText(presentation, tuple(fragments))
