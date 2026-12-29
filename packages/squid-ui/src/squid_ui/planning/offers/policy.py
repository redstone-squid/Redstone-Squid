"""Resolve inherited text constraints shared by all realization handlers."""

from bisect import bisect_right
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import chain
from types import EllipsisType
from typing import Literal

from squid_i18n import tree
from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    Shortening,
)
from squid_ui.native import NativeValue
from squid_ui.planning.composition import (
    DiscoveryCompletion,
    FragmentContract,
    OfferDiscovery,
    PageWeights,
    PlanningContext,
    RealizationOffer,
    RegionContract,
    SemanticOccurrence,
)
from squid_ui.planning.offers.navigation import grouped_control_key, pagination_chrome
from squid_ui.planning.realizations import (
    Realization,
    TableForm,
    TextRealization,
)
from squid_ui.planning.text_presentations import (
    _unsupported,
    text_cuts,
)
from squid_ui.target_types import Axis

type Offers[RenderTargetT] = (
    tuple[RealizationOffer[RenderTargetT, Realization], ...] | OfferDiscovery[RenderTargetT, Realization]
)


@dataclass(frozen=True, slots=True)
class OfferPolicy:
    """What a target can draw, which decides the realizations `semantic_offers` proposes.

    Attributes:
        table_forms: Table forms the target can draw, in order of preference.
        panels: Whether grouped content may become a panel (a Discord container or HTML section).
        nested_panels: Whether a panel may contain another panel.
        disabled_controls: Whether the target can show a disabled control instead of omitting it.
        character_budgets: Whether character budgets and `Paged` regions are honored.
            When False, those regions produce no offers.
        code_fence_chars: Enable standalone code pagers with this per-page fence cost, excluding the language.
        text_limit: Characters one text display may hold, unless the planning context sets a
            `DISPLAY_TEXT` capacity.
        panel_text_limit: Replaces `text_limit` for text inside a panel.
        heading_limit: Further caps the text of a shortened heading.
        row_controls: Buttons one row may hold.
        select_options_per_page: Options one fragment of a paged select can contain.
        overflow_items: Controls one overflow menu may hold, or None if the target has no such menu.
    """

    table_forms: tuple[TableForm, ...]
    panels: bool
    nested_panels: bool = True
    disabled_controls: bool = True
    character_budgets: bool = False
    text_limit: int | None = None
    panel_text_limit: int | None = None
    heading_limit: int | None = None
    row_controls: int | None = None
    select_options_per_page: int | None = None
    overflow_items: int | None = None
    code_fence_chars: int | None = None


@dataclass(frozen=True, slots=True)
class _TextConstraints:
    capacity: int | None
    keep: Literal["head", "tail"] | None
    spill: bool
    inside_panel: bool


@dataclass(frozen=True)
class OfferScope[RenderTargetT]:
    """The current offer's inputs. Read inherited text rules only when a handler needs them."""

    occurrence: SemanticOccurrence[RenderTargetT]
    context: PlanningContext
    policy: OfferPolicy

    @property
    def adapt_disabled(self) -> bool:
        """In strict mode let the target diagnose the unsupported control."""
        return not (self.policy.disabled_controls or self.context.strict)

    @cached_property
    def _constraints(self) -> _TextConstraints:
        loss = None
        ceiling = None
        inside_panel = False
        for ancestor in self.occurrence.ancestors():
            if loss is None and isinstance(
                ancestor, adaptations.Truncated | adaptations.Spilled | adaptations.BestEffort | adaptations.Intact
            ):
                loss = ancestor
            if not inside_panel:
                inside_panel = isinstance(ancestor, sem.Section | sem.Article | sem.Aside) or (
                    isinstance(ancestor, NativeValue) and ancestor.semantics.traits(ancestor).panel
                )
            cap = (
                ancestor.chars
                if isinstance(ancestor, adaptations.Paged)
                else ancestor.characters.ceiling
                if isinstance(ancestor, adaptations.Budgeted) and ancestor.characters is not None
                else None
            )
            if cap is not None:
                ceiling = min(ceiling, cap) if ceiling is not None else cap

        capacity = self.context.capacities.get(Axis.DISPLAY_TEXT, self.policy.text_limit)
        if inside_panel and self.policy.panel_text_limit is not None:
            capacity = self.policy.panel_text_limit
        if ceiling is not None:
            capacity = min(capacity, ceiling) if capacity is not None else ceiling
        keep = (
            loss.keep
            if isinstance(loss, adaptations.Truncated)
            else "head"
            if isinstance(loss, adaptations.BestEffort)
            else None
        )
        return _TextConstraints(
            capacity, keep, isinstance(loss, adaptations.Spilled | adaptations.BestEffort), inside_panel
        )

    @property
    def text_capacity(self) -> int | None:
        return self._constraints.capacity

    @property
    def keep(self) -> Literal["head", "tail"] | None:
        return self._constraints.keep

    @property
    def spill(self) -> bool:
        return self._constraints.spill

    @property
    def inside_panel(self) -> bool:
        return self._constraints.inside_panel

    def _with_page_breaks(
        self, offer: RealizationOffer[RenderTargetT, Realization], payload: TextRealization
    ) -> RealizationOffer[RenderTargetT, Realization]:
        """Declare legal continuations and give standalone code its own pager.

        Prefer line boundaries in code. Space breaks out on long lines and
        runs of empty lines so they cannot flood the search with page ends.
        """
        capacity = self.text_capacity
        if capacity is None:
            return offer
        length = sum(len(tree.plain(node)) for node in payload.nodes)
        # Several code blocks can fill a message even when each fits half a page.
        fences = self.policy.code_fence_chars
        standalone = (
            payload.role == "code"
            and fences is not None
            and self.context.navigation is not None
            # Permission to shorten asks for one block, not pages of everything.
            and self.keep is None
            and not any(
                isinstance(parent, sem.Paginated | adaptations.Paged | adaptations.Unbreakable)
                for parent in self.occurrence.ancestors()
            )
        )
        threshold = max(1, capacity // 32) if standalone else max(128, capacity // 2)
        if length <= min(capacity, threshold):
            return offer
        self.context.work.consume(length)
        cuts = tuple(text_cuts(payload.nodes, length))
        ends = cuts[0] if len(cuts) == 1 else tuple(chain.from_iterable(cuts))
        if payload.role == "code":
            plain = "".join(tree.plain(node) for node in payload.nodes)
            legal = ends if isinstance(ends, range) else set(ends)
            step, gap = max(1, min(256, capacity // 8)), max(1, capacity // 64)
            breaks: list[int] = []
            last = start = 0
            for line in plain.split("\n"):
                end = start + len(line) + 1
                if len(line) > (step if standalone else capacity // 2):
                    for cut in ends[bisect_right(ends, start) : bisect_right(ends, end - 1)]:
                        if cut - last >= step:
                            breaks.append(cut)
                            last = cut
                if end - last >= gap:
                    breaks.append(end)
                    last = end
                start = end
            ends = tuple(cut for cut in dict.fromkeys((*breaks, length)) if cut in legal and cut <= length)
        source = frozenset({self.occurrence.reference})
        if standalone and len(ends) > 1:
            # One source unit per legal chunk keeps certification from rebuilding
            # thousands of identical character anchors for each candidate.
            assert fences is not None
            offsets = (0, *ends)
            key = grouped_control_key(self.occurrence)
            return replace(
                offer,
                fragments=FragmentContract[Realization](
                    (source,) * len(ends),
                    tuple(range(1, len(ends) + 1)),
                    lambda start, end: payload.fragment(offsets[start], offsets[end]),
                    continuations=True,
                ),
                region=RegionContract(
                    key,
                    pagination_chrome(key, self.occurrence, self.context, self.policy.disabled_controls),
                    cursor_key=key,
                    weights=PageWeights(Axis.DISPLAY_TEXT, offsets, fences + len(payload.language)),
                ),
            )
        return replace(
            offer,
            fragments=FragmentContract[Realization](
                (source,) * length, tuple(ends), payload.fragment, continuations=True
            ),
        )

    def text_offers(
        self,
        full: RealizationOffer[RenderTargetT, Realization],
        payload: TextRealization,
        permission: Literal["head", "tail"] | EllipsisType | None = ...,
        priority: int = 0,
    ) -> Offers[RenderTargetT]:
        """Offer `full` plus each shorter cut of its text that fits the capacity.

        `permission` defaults to the enclosing `keep`. None offers only the full text, as does a
        request that must preserve content.
        """
        occurrence, context = self.occurrence, self.context
        if full.fragments is None and payload.role in ("paragraph", "code"):
            full = self._with_page_breaks(full, payload)
        if permission is ...:
            permission = self.keep
        text_capacity = self.text_capacity
        heading_limit = self.policy.heading_limit
        if permission is None or text_capacity is None or context.preserve_content:
            return (full,)
        if feature := _unsupported(payload.nodes):
            return OfferDiscovery((full,), DiscoveryCompletion.UNSUPPORTED, f"shortening inline {feature}")
        length = sum(len(tree.plain(node)) for node in payload.nodes)
        if not length:
            return (full,)
        cap = (
            min(text_capacity, heading_limit)
            if payload.role == "heading" and heading_limit is not None
            else text_capacity
        )
        upper = min(length - 1, max(0, cap - 1))
        context.work.consume(length + max(0, upper + 1))
        cuts = tuple(text_cuts(payload.nodes, upper, permission))
        retained_lengths = chain.from_iterable(reversed(run) for run in reversed(cuts))
        return (
            replace(full, preference_priority=priority),
            *(
                replace(
                    full,
                    key=f"shorten-{retained}",
                    payload=replace(payload, shortening=operation),
                    preference=length - retained,
                    effects=(*full.effects, *occurrence.scope_effects((operation,))),
                    fragments=None,
                    region=None,
                    preference_priority=priority,
                )
                for retained in chain(retained_lengths, (0,))
                for operation in (Shortening(occurrence.reference, retained, permission),)
            ),
            replace(
                full,
                key="shorten-empty",
                payload=replace(payload, shortening=Shortening(occurrence.reference, 0, permission), ellipsis=False),
                preference=length + 1,
                effects=(*full.effects, *occurrence.scope_effects((Shortening(occurrence.reference, 0, permission),))),
                fragments=None,
                region=None,
                preference_priority=priority,
            ),
        )
