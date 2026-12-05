"""Resolve inherited text constraints shared by all realization handlers."""

from dataclasses import dataclass, replace
from types import EllipsisType
from typing import Literal

from squid_i18n import tree
from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    Shortening,
)
from squid_ui.native import NativeTraits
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

type Offers[RenderTargetT, ContextT] = (
    tuple[RealizationOffer[RenderTargetT, ContextT, Realization], ...]
    | OfferDiscovery[RenderTargetT, ContextT, Realization]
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
        native_controls: Whether controls may use the target's native selects and entity pickers.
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
    native_controls: bool = False
    panel_text_limit: int | None = None
    heading_limit: int | None = None
    row_controls: int | None = None
    select_options_per_page: int | None = None


@dataclass(frozen=True, slots=True)
class OfferScope[RenderTargetT, ContextT]:
    """One occurrence's offer inputs, after its ancestors have set the text rules.

    Attributes:
        text_capacity: Characters the occurrence's text may use, or None when unconstrained.
        keep: Which end of the text the nearest `Truncated` or `BestEffort` ancestor lets shortening
            keep. None means the text may not be shortened.
        spill: Whether the nearest `Spilled` or `BestEffort` ancestor lets text continue onto later pages.
        inside_panel: Whether a block, section, article, aside, panel, or card encloses the occurrence.
    """

    occurrence: SemanticOccurrence[RenderTargetT, ContextT]
    context: PlanningContext
    policy: OfferPolicy
    text_capacity: int | None
    keep: Literal["head", "tail"] | None
    spill: bool
    inside_panel: bool

    @classmethod
    def for_occurrence(
        cls,
        occurrence: SemanticOccurrence[RenderTargetT, ContextT],
        context: PlanningContext,
        policy: OfferPolicy,
    ) -> OfferScope[RenderTargetT, ContextT]:
        """Resolve ancestor constraints before proposing this occurrence's realizations."""
        text_capacity = context.capacities.get(Axis.DISPLAY_TEXT, policy.text_limit)
        keep: Literal["head", "tail"] | None = None
        spill = False
        match adaptations.text_loss_permission(occurrence.ancestors()):
            case adaptations.Truncated(keep=keep):
                pass
            case adaptations.Spilled():
                spill = True
            case adaptations.BestEffort():
                keep, spill = "head", True
            case None:
                pass
        inside_panel = any(
            isinstance(ancestor, sem.Section | sem.Article | sem.Aside) or NativeTraits.of(ancestor).panel
            for ancestor in occurrence.ancestors()
        )
        if inside_panel and policy.panel_text_limit is not None:
            text_capacity = policy.panel_text_limit
        for ancestor in occurrence.ancestors():
            cap = (
                ancestor.chars
                if isinstance(ancestor, adaptations.Paged)
                else ancestor.characters.ceiling
                if isinstance(ancestor, adaptations.Budgeted) and ancestor.characters is not None
                else None
            )
            if cap is not None:
                text_capacity = min(text_capacity, cap) if text_capacity is not None else cap
        return cls(occurrence, context, policy, text_capacity, keep, spill, inside_panel)

    def page_breaks(self, payload: TextRealization) -> FragmentContract[Realization] | None:
        """Where long text may continue on the next page, or None when it is short.

        Code breaks only between lines, except every few hundred characters inside a line
        longer than half a page. Breaks closer than a sixty-fourth of a page are skipped, so
        a run of empty lines cannot flood the search with page ends.
        """
        capacity = self.text_capacity
        length = sum(len(tree.plain(node)) for node in payload.nodes)
        if capacity is None or length <= min(capacity, max(128, capacity // 2)):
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
        full: RealizationOffer[RenderTargetT, ContextT, Realization],
        payload: TextRealization,
        permission: Literal["head", "tail"] | EllipsisType | None = ...,
        priority: int = 0,
    ) -> Offers[RenderTargetT, ContextT]:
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
