"""Resolve source-referenced text, preserving provenance through composition."""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import groupby
from operator import itemgetter
from typing import Literal

from squid_i18n import tree
from squid_ui.authoring.presentations import SemanticRef, Shortening, TextPresentation
from squid_ui.content.text import Localization, resolve_text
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
    {"text", "sequence", "inline", "strong", "em", "s", "code_inline", "softbreak", "hardbreak", "link"}
)
_SUPPORTED = _SHORTENABLE | {"mention", "emoji", "timestamp", "discord_markup"}


def _unsupported(nodes: tuple[tree.Node, ...]) -> str | None:
    for node in nodes:
        if node.kind not in _SUPPORTED:
            return node.kind
        if found := _unsupported(node.children):
            return found
    return None


def text_cuts(nodes: tuple[tree.Node, ...], limit: int, keep: Literal["head", "tail"] = "head") -> Iterator[range]:
    """Yield runs of positive lengths that can be kept without splitting an entity."""
    offset = 0

    def visit(items: tuple[tree.Node, ...]) -> Iterator[range]:
        nonlocal offset
        for node in items if keep == "head" else reversed(items):
            if offset >= limit:
                return
            if node.children and node.kind in _SHORTENABLE:
                yield from visit(node.children)
                continue
            start = offset
            offset += len(tree.plain(node))
            if offset == start:
                continue
            if node.kind in _SHORTENABLE:
                yield range(start + 1, min(offset, limit) + 1)
            elif offset <= limit:
                yield range(offset, offset + 1)

    return visit(nodes)


def retained_length(nodes: tuple[tree.Node, ...], limit: int, keep: Literal["head", "tail"]) -> int:
    return max((cuts[-1] for cuts in text_cuts(nodes, limit, keep)), default=0)


def text_fragments(nodes: tuple[tree.Node, ...], size: int) -> tuple[tuple[tree.Node, ...], ...]:
    """Split near the requested size, carrying open styles across fragment boundaries."""
    size = max(1, size)
    fragment = used = 0

    def parts(items: tuple[tree.Node, ...]) -> Iterator[tuple[int, tree.Node]]:
        nonlocal fragment, used
        for node in items:
            if node.children and node.kind in _SHORTENABLE:
                for index, group in groupby(parts(node.children), key=itemgetter(0)):
                    children = tuple(child for _, child in group)
                    yield index, replace(node, children=children)
                continue
            length = len(tree.plain(node))
            start = 0
            while start < length:
                opaque = node.kind not in _SHORTENABLE
                if used >= size or (opaque and used and used + length > size):
                    fragment += 1
                    used = 0
                end = length if opaque else min(length, start + size - used)
                used += end - start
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
        nodes = resolve_text(text, localization).nodes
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
