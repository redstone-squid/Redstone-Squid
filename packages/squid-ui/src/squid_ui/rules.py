"""Give nodes in one subtree another form without editing the code that built them.

A rule pairs a selector with a change. `styled` applies rules to its children only,
after components expand and before planning, so rules reach nodes that widgets built.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from re import Pattern
from types import MappingProxyType
from typing import Any, ClassVar, cast

from squid_ui.authoring.presentations import Correspondence, Fidelity
from squid_ui.content.text import InlineStyle
from squid_ui.errors import LayoutInvariantError
from squid_ui.factories._inputs import ChildLike, _children
from squid_ui.paths import Step
from squid_ui.selectors.core import Selector
from squid_ui.target_types import Renderable, RenderTarget, Structure

ORIGINAL = "original"
"""The choice key of the node an offer rule matched."""


@dataclass(frozen=True, slots=True)
class Offered:
    """A form for a matched node, and what a reader loses when it is used."""

    node: Renderable[Any, Any]
    fidelity: Fidelity
    correspondence: tuple[Correspondence, ...] = ()


def offered(
    node: Renderable[Any, Any], *, fidelity: Fidelity, correspondence: tuple[Correspondence, ...] = ()
) -> Offered:
    """Describe a form from an `offer` rule.

    Controls match the original by key. Text without a matching key stands for all of the
    original's remaining text. Pass ``correspondence`` when that is not accurate.
    """
    return Offered(node, fidelity, correspondence)


@dataclass(frozen=True, slots=True)
class OfferRule:
    name: str
    selector: Selector[Any]
    build: Callable[[Any], Offered | None]


@dataclass(frozen=True, slots=True)
class ShowRule:
    name: str
    selector: Selector[Any]
    build: Callable[[Any], Renderable[Any, Any] | None]


@dataclass(frozen=True, slots=True)
class DefaultsRule:
    name: str
    kind: type[Any]
    values: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class TextRule:
    name: str
    pattern: Pattern[str]
    style: InlineStyle


type Rule = OfferRule | ShowRule | DefaultsRule | TextRule
_RULES = (OfferRule, ShowRule, DefaultsRule, TextRule)


@dataclass(frozen=True, slots=True)
class Styled[RenderTargetT = RenderTarget, ContextT = object](Renderable[RenderTargetT, ContextT]):
    """Children with the rules that apply to them. Planning replaces it with its children."""

    STRUCTURE: ClassVar[Structure] = Structure(layout=("children",))

    children: tuple[Renderable[RenderTargetT, ContextT], ...]
    rules: tuple[Rule, ...]


@dataclass(frozen=True, slots=True)
class RuleUse:
    """One node a rule applied to. ``key`` is the node's key, or a generated one."""

    rule: str
    key: Step
    choice: str | None = None
    """An offered form's key in `PlanReport.selected_offers`, or None when the rule always applies."""


def offer[T](selector: Selector[T]) -> Callable[[Callable[[T], Offered | None]], OfferRule]:
    """Let the planner choose another form for every node that ``selector`` matches.

    The original stays available and is preferred, then forms in rule order. Return None
    to leave a node alone. The function's name identifies the form in plan reports.
    Rules in the same or an outer scope do not change the returned form.
    """

    def rule(build: Callable[[T], Offered | None]) -> OfferRule:
        name = getattr(build, "__name__", "")
        if not name or name == ORIGINAL:
            message = f"an offer rule needs a named function that is not called {ORIGINAL!r}"
            raise LayoutInvariantError(message)
        return OfferRule(name, selector, build)

    return rule


def show[T](selector: Selector[T]) -> Callable[[Callable[[T], Renderable[Any, Any] | None]], ShowRule]:
    """Always replace every node that ``selector`` matches with what the function returns.

    Return None to leave a node alone. The replacement must keep the node's controls and
    pagers, with the same keys and handlers; labels and layout may change. The function
    receives a node whose descendants the rule has already replaced, and is not applied to
    its own output. Later rules and every `offer` rule see the replacement.
    """

    def rule(build: Callable[[T], Renderable[Any, Any] | None]) -> ShowRule:
        return ShowRule(getattr(build, "__name__", "show"), selector, build)

    return rule


def defaults(kind: type[Any], **values: object) -> DefaultsRule:
    """Fill in arguments that the author of a node left out, such as ``page_size`` of a `List`.

    A value the author passed always wins, even one equal to the usual default. The class
    lists the arguments it supports in ``DEFAULTS``.
    """
    supported: frozenset[str] = getattr(kind, "DEFAULTS", frozenset())
    if not values or not values.keys() <= supported:
        names = ", ".join(sorted(supported)) or "no arguments"
        message = f"{kind.__name__} supports defaults for {names}, not {', '.join(sorted(values)) or 'none'}"
        raise TypeError(message)
    return DefaultsRule(f"defaults({kind.__name__})", kind, MappingProxyType(values))


def show_text(pattern: str | Pattern[str], style: InlineStyle = "strong") -> TextRule:
    """Style matching words in paragraphs, notes, quotes, list entries, field values and table cells.

    Headings and control labels are left alone. Matching runs on the translated text a
    reader sees, so it also finds words in captured values such as names people typed.
    `squid_i18n.restyle` describes what one match can span.
    """
    compiled = re.compile(pattern) if isinstance(pattern, str) else pattern
    return TextRule(f"text({compiled.pattern})", compiled, style)


def styled[RenderTargetT = RenderTarget, ContextT = object](
    *parts: Rule | ChildLike[RenderTargetT, ContextT],
) -> Styled[RenderTargetT, ContextT]:
    """Apply rules to the children passed with them.

    `show`, `show_text` and `defaults` rules run in order, then `offer` rules add forms of the result. When scopes
    nest, the inner rules apply first and their forms are preferred. Rules
    do not reach content that `ui.context` generates while planning.
    """
    rules = tuple(part for part in parts if isinstance(part, _RULES))
    children = tuple(part for part in parts if not isinstance(part, _RULES))
    return Styled(_children(cast(tuple[ChildLike[RenderTargetT, ContextT], ...], children)), rules)
