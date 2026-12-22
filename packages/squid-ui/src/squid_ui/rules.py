"""Give nodes in one subtree another form without editing the code that built them.

A rule pairs a selector with a change. `styled` applies rules to its children only,
after components expand and before planning, so rules reach nodes that widgets built.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, cast

from squid_ui.authoring.presentations import Correspondence, Fidelity
from squid_ui.errors import LayoutInvariantError
from squid_ui.factories._inputs import ChildLike, _children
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


type Rule = OfferRule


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
    key: str
    choice: str
    """The offer key that `PlanReport.selected_offers` shows when the planner uses this form."""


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


def styled[RenderTargetT = RenderTarget, ContextT = object](
    *parts: Rule | ChildLike[RenderTargetT, ContextT],
) -> Styled[RenderTargetT, ContextT]:
    """Apply rules to the children passed with them.

    When scopes nest, the inner rules apply first and their forms are preferred. Rules
    do not reach content that `ui.context` generates while planning.
    """
    rules = tuple(part for part in parts if isinstance(part, OfferRule))
    children = tuple(part for part in parts if not isinstance(part, OfferRule))
    return Styled(_children(cast(tuple[ChildLike[RenderTargetT, ContextT], ...], children)), rules)
