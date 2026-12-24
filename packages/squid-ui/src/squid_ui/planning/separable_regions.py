"""Recognise paged regions whose costs add up, for targets that realize children in order."""

from typing import Any

from squid_ui.authoring.adaptations import Budgeted
from squid_ui.planning.composition import CandidateComposition, Placement
from squid_ui.planning.realizations import (
    ActionsRealization,
    FlowRealization,
    PanelRealization,
    SelectRealization,
    TextRealization,
    TextSequenceRealization,
)

_PAGES = (ActionsRealization, SelectRealization, TextRealization, TextSequenceRealization)
"""Pages besides plain flows whose controls only add to what they already use."""


def regions_are_separable(root: CandidateComposition[Any, Any], *, panels_have_limits: bool = False) -> bool:
    """Whether every pager sits in plain flows and panels, which cost the same however their content is arranged.

    Other containers, such as sections and clusters, can fold neighbours together. An
    enclosing pager, or a budget shared by two pagers, ties them to each other, and so does
    a panel when `panels_have_limits` of their own.
    """
    separable = True

    def visit(part: CandidateComposition[Any, Any], *, plain: bool) -> int:
        """Check everything under `part` and return how many pagers it holds."""
        nonlocal separable
        offer, payload = part.offer, part.offer.payload
        framed = type(payload) is PanelRealization and payload.framed
        transparent = type(payload) is FlowRealization or (
            type(payload) is PanelRealization and payload.thumbnail is None
        )
        if isinstance(payload, ActionsRealization) and offer.occurrence.placement is not Placement.NAVIGATION:
            # Buttons pack into rows, so neither page controls nor an overflow menu may join the last one.
            separable &= not payload.more and all(
                isinstance(child.offer.payload, ActionsRealization | TextRealization)
                for child in part.children
                if child.offer.occurrence.placement is Placement.NAVIGATION
            )
        paged = offer.region is not None
        if paged:
            separable &= plain and (transparent or type(payload) in _PAGES)
        regions = paged + sum(visit(child, plain=plain and transparent and not paged) for child in part.children)
        value = offer.occurrence.graph.units[offer.occurrence.reference].value
        if isinstance(value, Budgeted):
            separable &= regions <= (0 if value.limits else 1)
        if framed and panels_have_limits:
            separable &= regions <= 1
        return regions

    visit(root, plain=True)
    return separable
