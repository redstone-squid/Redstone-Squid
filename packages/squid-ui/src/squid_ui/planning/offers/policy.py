"""Resolve inherited text constraints shared by all realization handlers."""

from dataclasses import dataclass, replace
from functools import cached_property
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
    PlanningContext,
    RealizationOffer,
    SemanticOccurrence,
)
from squid_ui.planning.realizations import (
    Realization,
    TableForm,
    TextRealization,
)
from squid_ui.planning.text_presentations import (
    _unsupported,
    text_ends,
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
        text_limit: Characters one text display may hold, unless the planning context sets a
            `DISPLAY_TEXT` capacity.
        panel_text_limit: Replaces `text_limit` for text inside a panel.
        heading_limit: Further caps the text of a shortened heading.
        row_controls: Buttons one row may hold.
        select_options_per_page: Options one fragment of a paged select can contain.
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

    def page_breaks(self, payload: TextRealization) -> FragmentContract[Realization] | None:
        """Where long text may continue on the next page, or None when it is short.

        Code breaks only between lines, except every few hundred characters inside a line
        longer than half a page. Breaks closer than a sixty-fourth of a page are skipped, so
        a run of empty lines cannot flood the search with page ends.
        """
        capacity = self.text_capacity
        if capacity is None:
            return None
        length = sum(len(tree.plain(node)) for node in payload.nodes)
        if length <= min(capacity, max(128, capacity // 2)):
            return None
        self.context.work.consume(length)
        ends = text_ends(payload.nodes)
        if payload.role == "code":
            plain = "".join(tree.plain(node) for node in payload.nodes)
            legal = set(ends)
            step, gap = max(1, min(256, capacity // 8)), max(1, capacity // 64)
            breaks: list[int] = []
            last = start = 0
            for line in plain.split("\n"):
                end = start + len(line) + 1
                if len(line) > capacity // 2:
                    for cut in ends:
                        if start < cut < end and cut - last >= step:
                            breaks.append(cut)
                            last = cut
                if end - last >= gap:
                    breaks.append(end)
                    last = end
                start = end
            ends = tuple(cut for cut in dict.fromkeys((*breaks, length)) if cut in legal and cut <= length)
        return FragmentContract(
            (frozenset({self.occurrence.reference}),) * length, ends, payload.fragment, continuations=True
        )

    def text_offers(
        self,
        full: RealizationOffer[RenderTargetT, Realization],
        payload: TextRealization,
        permission: Literal["head", "tail"] | EllipsisType | None = ...,
        priority: int = 0,
    ) -> Offers[RenderTargetT]:
        """Offer `full` plus each shorter cut of its text that fits the capacity.

        `permission` defaults to the enclosing `keep`; None offers only the full text.
        """
        occurrence, context = self.occurrence, self.context
        if permission is ...:
            permission = self.keep
        text_capacity = self.text_capacity
        heading_limit = self.policy.heading_limit
        if permission is None or text_capacity is None:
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
        cuts = (0, *text_ends(payload.nodes))
        retained_lengths = sorted(
            {retained for end in cuts if (retained := end if permission == "head" else length - end) <= upper},
            reverse=True,
        )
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
                    preference_priority=priority,
                )
                for retained in retained_lengths
                for operation in (Shortening(occurrence.reference, retained, permission),)
            ),
            replace(
                full,
                key="shorten-empty",
                payload=replace(payload, shortening=Shortening(occurrence.reference, 0, permission), ellipsis=False),
                preference=length + 1,
                effects=(*full.effects, *occurrence.scope_effects((Shortening(occurrence.reference, 0, permission),))),
                fragments=None,
                preference_priority=priority,
            ),
        )
