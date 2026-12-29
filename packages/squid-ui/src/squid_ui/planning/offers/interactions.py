"""Offer realizations and bindings for semantic interaction controls."""

from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Any, cast

from squid_i18n import tree
from squid_ui._fingerprints import content_fingerprint
from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    InteractionChange,
    Omission,
    SemanticRef,
)
from squid_ui.chrome import Chrome
from squid_ui.content.text import Localization, Text
from squid_ui.interactions.choices import SelectionWindow
from squid_ui.interactions.forms import FormBinding
from squid_ui.pages import Continuation
from squid_ui.palette import ActionStyle
from squid_ui.paths import Position
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    BoundFragment,
    FragmentContract,
    OccurrenceId,
    Placement,
    RealizationOffer,
    RegionContract,
    SemanticOccurrence,
)
from squid_ui.planning.control_bindings import (
    action_binding,
    choice_binding,
    entity_binding,
    form_binding,
    toggle_binding,
)
from squid_ui.planning.interaction_handlers import (
    ChooseChoice,
    CloseItem,
    FocusItem,
    GoToDestination,
    ItemCommit,
    NavigationCommit,
    SelectDestination,
    ToggleDetails,
)
from squid_ui.planning.interaction_semantics import DisclosureToggle, ItemBack, ItemSummary, NavigationChoice
from squid_ui.planning.offers.choices import choice_select, option_rows, readonly_menu, unavailable_choice
from squid_ui.planning.offers.content import _list_offers, container_offers
from squid_ui.planning.offers.navigation import control_key, cursor_key, pagination_chrome
from squid_ui.planning.offers.policy import Offers, OfferScope
from squid_ui.planning.realizations import (
    ActionsRealization,
    ControlRealization,
    DisclosureRealization,
    EntityRealization,
    FlowRealization,
    Realization,
    ReferencedText,
    SelectRealization,
    TextRealization,
    TextSequenceRealization,
)
from squid_ui.planning.semantic_index import ItemBranch
from squid_ui.planning.structure import disclosure_state, navigation_current, opened_item
from squid_ui.target_types import Capability


def _item_summary_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: ItemSummary[Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "item-heading",
            TextRealization(
                Text(value.item.label.content).document(context.localization).nodes, role="heading", level=3
            ),
        ),
    )


def _item_back_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: ItemBack[Any]) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    key = control_key(occurrence, consume=context.work.consume)
    label = Text(context.chrome.back).document(context.localization).plain()
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "item-back",
            ControlRealization(label, controls.Action(key, value.items.opened.policy.mode)),
            interaction=True,
            binding=value.items.opened.policy.bind(
                key,
                CloseItem(ItemCommit(value.items.opened, occurrence.parent.name.id(), context.presentation)),
                guard_path=occurrence.reference.keys[:-1],
            ),
        ),
    )


def _item_branch_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: ItemBranch[RenderTargetT, Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    refs = occurrence.graph.children.get(occurrence.reference, ())
    children = tuple(
        SemanticOccurrence(
            OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
            occurrence.graph,
            ref,
            Placement.HEADER if index == 0 and len(refs) > 1 else occurrence.placement,
            occurrence.origin,
            palette=context.palette,
            enclosing=occurrence.enclosing,
        )
        for index, ref in enumerate(refs)
    )
    return (
        RealizationOffer[RenderTargetT, Realization](occurrence, "item-detail", FlowRealization(), children, flow=True),
    )


def _items_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.Items[RenderTargetT, Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    opened = opened_item(value, occurrence.unit.name.id(), context.presentation)
    refs = occurrence.graph.children.get(occurrence.reference, ())
    context.work.consume(len(refs))
    if opened is not None:
        visible = tuple(ref for ref in refs if ref.keys[-1] in (opened, Position("back")))
        children = tuple(
            SemanticOccurrence(
                OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
                occurrence.graph,
                ref,
                Placement.FOOTER if ref.keys[-1] == Position("back") else occurrence.placement,
                occurrence.origin,
                palette=context.palette,
                enclosing=occurrence.enclosing,
            )
            for ref in visible
        )
        pager = cursor_key(occurrence, item=opened)
        return (
            RealizationOffer[RenderTargetT, Realization](
                occurrence,
                "items.opened",
                FlowRealization(),
                children,
                flow=True,
                region=RegionContract(
                    pager,
                    pagination_chrome(
                        pager, occurrence, scope.context, scope.policy.disabled_controls, default_controls=True
                    ),
                    cursor_key=pager,
                ),
            ),
        )
    if not value.items:
        return (RealizationOffer[RenderTargetT, Realization](occurrence, "items.empty", FlowRealization(), flow=True),)
    key = control_key(occurrence, consume=context.work.consume)
    summaries: list[ReferencedText] = []
    item_options: list[controls.Option] = []
    for item, ref in zip(value.items, refs[:-1], strict=True):
        label = Text(item.label.content).document(context.localization).nodes
        nodes = label
        if item.summary is not None:
            nodes += (tree.literal(" — "), *Text(item.summary).document(context.localization).nodes)
        summaries.append(ReferencedText(SemanticRef((*ref.keys, Position("summary"))), nodes))
        item_options.append(controls.Option("".join(tree.plain(node) for node in label), item.key))
    payload = SelectRealization(
        controls.Select(
            tuple(item_options),
            controls.Action(key, value.opened.policy.mode),
            Text(context.chrome.select_item).document(context.localization).plain(),
        ),
        summaries=tuple(summaries),
    )
    pager = cursor_key(occurrence)
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "items.overview",
            payload,
            interaction=True,
            binding=value.opened.policy.bind(
                key,
                FocusItem(ItemCommit(value.opened, occurrence.unit.name.id(), context.presentation)),
                guard_path=occurrence.reference.keys,
            ),
            fragments=FragmentContract(
                tuple(frozenset({summary.reference}) for summary in summaries),
                tuple(range(1, len(summaries) + 1)),
                payload.fragment,
            ),
            region=RegionContract(
                pager,
                pagination_chrome(
                    pager, occurrence, scope.context, scope.policy.disabled_controls, default_controls=True
                ),
                cursor_key=pager,
                max_units=scope.policy.select_options_per_page,
            ),
        ),
    )


def _disclosure_toggle_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: DisclosureToggle[Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    details = value.details
    state_key = occurrence.parent.name.id()
    open_ = disclosure_state(details, state_key, context.presentation)
    key = control_key(occurrence, consume=context.work.consume)
    label = Text(details.summary.content).document(context.localization).plain()
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "disclosure-toggle",
            ControlRealization(label, controls.Action(key, details.open.policy.mode)),
            interaction=True,
            binding=details.open.policy.bind(key, ToggleDetails(details, state_key, open_, context.presentation)),
        ),
    )


def _details_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.Details[RenderTargetT, Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    open_ = disclosure_state(value, occurrence.unit.name.id(), context.presentation)
    refs = occurrence.graph.children.get(occurrence.reference, ())
    visible = refs if open_ else refs[:1]
    context.work.consume(len(visible))
    children = tuple(
        SemanticOccurrence(
            OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
            occurrence.graph,
            ref,
            Placement.HEADER if open_ and len(refs) > 1 and index == 0 else occurrence.placement,
            occurrence.origin,
            palette=context.palette,
            enclosing=occurrence.enclosing,
        )
        for index, ref in enumerate(visible)
    )
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence, "disclosure", DisclosureRealization(open_), children, flow=True
        ),
    )


def _navigation_choice_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: NavigationChoice[Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    navigation, option = value.navigation, value.option
    state_key = occurrence.parent.name.id()
    current = navigation_current(navigation, state_key, context.presentation)
    key = control_key(occurrence, consume=context.work.consume)
    label = Text(option.label).document(context.localization).plain()
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "destination",
            ControlRealization(
                label,
                controls.Action(key, navigation.current.policy.mode),
                style=ActionStyle.PRIMARY if option.key == current else ActionStyle.SECONDARY,
                current=option.key == current,
            ),
            interaction=True,
            binding=navigation.current.policy.bind(
                key,
                GoToDestination(NavigationCommit(navigation.current, state_key, context.presentation), option.key),
                label=option.label,
                guard_path=occurrence.reference.keys[:-1],
            ),
        ),
    )


def _navigation_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.Navigation[Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    refs = occurrence.graph.children.get(occurrence.reference, ())
    available = tuple((ref, option) for ref, option in zip(refs, value.options, strict=True) if option.available)
    context.work.consume(len(refs))
    pager = cursor_key(occurrence)
    contract = RegionContract(
        pager,
        pagination_chrome(pager, occurrence, scope.context, scope.policy.disabled_controls, default_controls=True),
        cursor_key=pager,
    )
    individual = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "navigation.individual",
        ActionsRealization(navigation=True),
        tuple(
            SemanticOccurrence(
                OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
                occurrence.graph,
                ref,
                occurrence.placement,
                occurrence.origin,
                palette=context.palette,
                enclosing=occurrence.enclosing,
            )
            for ref, _ in available
        ),
        flow=True,
        region=contract,
    )
    if not available:
        return (individual,)
    state_key = occurrence.unit.name.id()
    current = navigation_current(value, state_key, context.presentation)
    key = control_key(occurrence, consume=context.work.consume)
    payload = SelectRealization(
        controls.Select(
            tuple(
                controls.Option(
                    Text(option.label).document(context.localization).plain(),
                    option.key,
                    default=option.key == current,
                )
                for _, option in available
            ),
            controls.Action(key, value.current.policy.mode),
        ),
        navigation=True,
    )
    grouped = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "navigation.grouped",
        payload,
        interaction=True,
        binding=value.current.policy.bind(
            key,
            SelectDestination(NavigationCommit(value.current, state_key, context.presentation)),
            guard_path=occurrence.reference.keys,
        ),
        fragments=FragmentContract(
            tuple(frozenset({ref}) for ref, _ in available), tuple(range(1, len(available) + 1)), payload.fragment
        ),
        region=replace(contract, max_units=scope.policy.select_options_per_page),
    )
    prefer_grouped = value.display == sem.NavigationDisplay.GROUPED or (
        value.display == sem.NavigationDisplay.AUTO and len(available) > 5
    )
    return (
        (grouped, replace(individual, preference=1)) if prefer_grouped else (individual, replace(grouped, preference=1))
    )


@dataclass(frozen=True, slots=True)
class _ChoiceMenu:
    menu: sem.Choices[Any]
    selection: sem.ChoiceOwnership[Any]
    key: str
    select: SelectRealization
    reference: SemanticRef
    disabled_controls: bool
    chrome: Chrome
    localization: Localization

    def fragment(self, start: int, end: int) -> BoundFragment[Realization]:
        return self.fit(self.select.node.options[start:end])

    def fit(
        self, options: tuple[controls.Option, ...], rows: tuple[ReferencedText, ...] | None = None
    ) -> BoundFragment[Realization]:
        # A single pick always replaces the previous pick, even on a different page.
        selected = self.selection.value if self.menu.retained and self.menu.maximum > 1 else ()
        window = SelectionWindow(frozenset(option.value for option in options))
        low, high = window.bounds(map(str, selected), self.menu.minimum, self.menu.maximum)
        blocked = high < max(1, low)
        placeholder = self.select.node.placeholder
        if blocked and self.menu.available:
            reason = (
                self.chrome.multi_choice_limit if high == 0 else self.chrome.multi_choice_too_few(self.menu.minimum)
            )
            hint = Text(reason).document(self.localization)
            if not self.disabled_controls:
                # A page with no legal action still has results to read and navigation.
                if rows is None:
                    rows = option_rows(options, self.reference, self.chrome, self.localization)
                return BoundFragment(TextSequenceRealization(rows, notice=hint.nodes), None)
            placeholder = hint.plain()
        node = replace(
            self.select.node,
            options=options,
            placeholder=placeholder,
            min_values=0 if blocked else low,
            max_values=max(1, high),
            disabled=self.select.node.disabled or blocked,
        )
        return BoundFragment(
            replace(self.select, node=node, summaries=rows), choice_binding(self.key, self.menu, self.selection, window)
        )


@dataclass(frozen=True, slots=True)
class _MenuRows:
    """Draw the options belonging to a fitted slice of a list, including continued rows."""

    menu: _ChoiceMenu
    options: tuple[tuple[controls.Option, ...], ...]
    sequence: TextSequenceRealization

    def fragment(self, start: int, end: int) -> BoundFragment[Realization]:
        rows = replace(self.sequence, items=self.sequence.items[start:end]).display_items
        options = tuple(option for row in rows for option in self.options[row.ordinal - 1])
        if not options:
            return BoundFragment(TextSequenceRealization(rows), None)
        return self.menu.fit(options, rows)


def _choice_window_offers[R](scope: OfferScope[R], window: sem.ChoiceWindow[Any]) -> Offers[R]:
    menu = window.children[-1]
    capacity = scope.policy.select_options_per_page or len(menu.choices)
    if (
        len(window.children) == 1
        and not menu.retained
        and window.continuation is None
        and not window.needs_pages(capacity)
    ):
        return container_offers(scope, window)

    occurrence, context = scope.occurrence, scope.context
    graph = occurrence.graph
    refs = graph.children[occurrence.reference]
    key = control_key(replace(occurrence, reference=refs[-1]), consume=context.work.consume)
    payload, _ = choice_select(menu, key, context, reference=refs[-1])
    selection = menu.selection
    assert not isinstance(selection, sem.RoutedSelection), "ChoiceWindow accepts only callbacks"
    fitted = _ChoiceMenu(
        menu, selection, key, payload, refs[-1], scope.policy.disabled_controls, context.chrome, context.localization
    )
    count = len(payload.node.options)
    pager = f"{key}.windows.{content_fingerprint(option.value for option in payload.node.options)}"
    region = RegionContract(
        pager,
        pagination_chrome(
            key,
            occurrence,
            context,
            scope.policy.disabled_controls,
            default_controls=True,
            page_footer=context.chrome.split_page_footer if window.continuation is not None else None,
            footer=(lambda _: footer) if (footer := window.footer) is not None else None,
        ),
        cursor_key=pager,
        max_units=capacity,
    )
    full = fitted.fragment(0, count)
    complete = RealizationOffer[R, Realization](
        occurrence,
        "choices.window",
        full.payload,
        interaction=full.binding is not None,
        binding=full.binding,
        region=region,
    )
    if len(refs) == 1:
        if (owner := window.continuation) is not None:
            region = replace(
                region,
                owner=owner,
                cursor_key=f"{pager}.{owner.revision}",
                chrome=pagination_chrome(
                    key, occurrence, context, scope.policy.disabled_controls, continuation=owner.controls
                ),
            )
        ends = (*range(capacity, count, capacity), count)
        return (
            replace(
                complete,
                fragments=FragmentContract(
                    (frozenset({refs[-1]}),) * count,
                    ends,
                    fitted.fragment,
                    continuations=True,
                    anchors=tuple(SemanticRef((*refs[-1].keys, choice.key)) for choice in menu.choices),
                ),
                region=replace(region, required_ends=ends),
            ),
        )

    listing_ref = refs[0]
    if isinstance(graph.units[listing_ref].value, adaptations.Truncated):
        (listing_ref,) = graph.children[listing_ref]
    listing = graph.units[listing_ref].value
    assert isinstance(listing, sem.List)
    if isinstance(listing.page, Continuation):
        region = replace(
            region,
            cursor_key=f"{pager}.{listing.page.revision}",
            chrome=pagination_chrome(
                key, occurrence, context, scope.policy.disabled_controls, continuation=listing.page.controls
            ),
        )
    # The existing list offers already describe the allowed fallbacks, long-row continuations,
    # and required group boundaries. Give each fitted slice precisely its rows' options.
    row_scope = replace(scope, occurrence=replace(occurrence, reference=listing_ref))
    options = payload.node.options
    if window.option_counts:
        offset = 0
        groups = []
        for size in window.option_counts:
            groups.append(options[offset : offset + size])
            offset += size
        # Keep each item's commands on the same page, including after a
        # long text row splits across pages.
        capacity = max(1, capacity // max(window.option_counts))
    else:
        groups = [(option,) for option in options]
    group_size = min(listing.group_size or listing.page_size or capacity, capacity)
    split = listing.split_footer if listing.group_size is not None else context.chrome.split_page_footer
    offers = _list_offers(row_scope, replace(listing, group_size=group_size, page_size=None, split_footer=split))
    windows: list[RealizationOffer[R, Realization]] = []
    for offer in offers:
        assert isinstance(offer.payload, TextSequenceRealization)
        assert offer.fragments is not None and offer.region is not None
        rows = _MenuRows(fitted, tuple(groups), offer.payload)
        windows.append(
            replace(
                complete,
                key=f"choices.window.{offer.key}",
                payload=rows.fragment(0, len(offer.payload.items)).payload,
                fragments=replace(offer.fragments, payload=rows.fragment),
                region=replace(
                    region,
                    required_ends=offer.region.required_ends,
                    owner=offer.region.owner,
                    max_units=capacity if len(offer.payload.items) == len(listing.items) else None,
                ),
                preference=offer.preference,
                effects=offer.effects,
            )
        )
    return tuple(windows)


def _single_choice_fragment(
    payload: SelectRealization, key: str, menu: sem.Choices[Any], reference: SemanticRef
) -> BoundFragment[Realization]:
    """Only the keys in this rendered page may replace a single selection."""
    assert not isinstance(menu.selection, sem.RoutedSelection)
    window = SelectionWindow(frozenset(option.value for option in payload.node.options))
    binding = choice_binding(key, menu, menu.selection, window, guard_path=reference.keys if menu.rows else None)
    return BoundFragment(payload, binding)


def _choice_rows_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.Choices[Any]
) -> Offers[RenderTargetT]:
    """Offer rowed choices as buttons in their rows, else a menu or, with nothing to pick, a list."""
    occurrence = scope.occurrence
    context = scope.context
    graph = occurrence.graph
    rows = graph.children[occurrence.reference]
    children = tuple(
        SemanticOccurrence(
            OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
            graph,
            ref,
            occurrence.placement,
            occurrence.origin,
            palette=context.palette,
            enclosing=occurrence.enclosing,
        )
        for ref in rows
    )
    refs = tuple(ref for row in rows for ref in graph.children[row])
    presses = tuple(cast(sem.Action[Any], graph.units[ref].value) for ref in refs)
    contract = RegionContract(
        cursor_key(occurrence),
        pagination_chrome(cursor_key(occurrence), occurrence, scope.context, scope.policy.disabled_controls),
        cursor_key=cursor_key(occurrence),
    )
    buttons = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "choices.buttons",
        ActionsRealization(),
        children,
        flow=True,
        region=contract,
        preference_priority=int(value.flexibility),
    )
    previous = set(value.selection.value)
    available = tuple(index for index, choice in enumerate(value.choices) if choice.available)
    # A press changes only one key. A menu can reach the minimum in one
    # submission and swap choices when the exact count must stay fixed.
    can_press = value.minimum <= len(previous) + 1 and (value.maximum <= 1 or value.minimum < value.maximum)
    button_offers = (
        (buttons,)
        if (can_press or not value.available or not available)
        and (
            scope.policy.row_controls is None
            or all(len(row.choices) <= scope.policy.row_controls for row in value.rows)
        )
        and (scope.policy.disabled_controls or all(press.available for press in presses))
        else ()
    )
    labels = tuple(Text(press.label).document(context.localization).plain() for press in presses)

    def unavailable(start: int, end: int) -> tuple[ReferencedText, ...]:
        # Only choices absent from the menu need a separate explanation.
        summaries: list[ReferencedText] = []
        for index in range(start, end):
            choice = value.choices[index]
            if choice.available:
                continue
            summaries.append(
                unavailable_choice(refs[index], labels[index], selected=choice.key in previous, context=context)
            )
        return tuple(summaries)

    if not available:
        payload = TextSequenceRealization(unavailable(0, len(refs)))
        return (
            *button_offers,
            RealizationOffer[RenderTargetT, Realization](
                occurrence,
                "choices.readonly",
                payload,
                preference=1,
                fragments=FragmentContract(
                    tuple(frozenset({ref}) for ref in refs), tuple(range(1, len(refs) + 1)), payload.fragment
                ),
                region=contract,
                preference_priority=int(value.flexibility),
            ),
        )
    action = control_key(occurrence, consume=context.work.consume)
    menu, binding = choice_select(value, action, context, row_labels=labels, reference=occurrence.reference)
    readonly = readonly_menu(replace(menu, summaries=unavailable(0, len(refs)) or None), occurrence.reference, context)
    if readonly is not None:
        return (
            *button_offers,
            RealizationOffer[RenderTargetT, Realization](
                occurrence,
                "choices.readonly",
                readonly,
                preference=1,
                preference_priority=int(value.flexibility),
            ),
        )
    if value.maximum != 1:
        # Splitting a multiple choice across pages would drop the choices made elsewhere.
        return (
            *button_offers,
            RealizationOffer[RenderTargetT, Realization](
                occurrence,
                "choices.select",
                replace(menu, summaries=unavailable(0, len(refs)) or None),
                preference=1,
                preference_priority=int(value.flexibility),
                interaction=True,
                binding=binding,
            ),
        )
    # Attach unavailable choices to a neighbouring available one. Every menu
    # fragment then keeps its summaries and at least one valid option.
    boundaries = (0, *available[1:], len(refs))

    def fragment(start: int, end: int) -> BoundFragment[Realization]:
        payload = replace(
            menu.fragment(start, end),
            summaries=unavailable(boundaries[start], boundaries[end]) or None,
        )
        return _single_choice_fragment(payload, action, value, occurrence.reference)

    select = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "choices.select",
        replace(menu, summaries=unavailable(0, len(refs)) or None),
        preference=1,
        fragments=FragmentContract(
            tuple(frozenset(refs[start:end]) for start, end in pairwise(boundaries)),
            tuple(range(1, len(available) + 1)),
            fragment,
        ),
        region=replace(contract, max_units=scope.policy.select_options_per_page),
        preference_priority=int(value.flexibility),
        interaction=True,
        binding=binding,
    )
    return (*button_offers, select)


def _entity_picker_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.EntityPicker[Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    previous = value.selection.value
    key = control_key(occurrence, consume=context.work.consume)
    options = tuple(
        controls.Option(
            Text(choice.label).document(context.localization).plain(),
            choice.ref.encode(),
            Text(choice.description).document(context.localization).plain() if choice.description is not None else None,
            choice.ref in previous,
        )
        for choice in value.choices
        if choice.available
    )
    placeholder = (
        Text(value.placeholder).document(context.localization).plain() if value.placeholder is not None else None
    )
    native = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "entity",
        EntityRealization(
            controls.EntitySelect(
                value.entity_type,
                key,
                placeholder,
                previous,
                value.conversation_types,
                value.minimum,
                value.maximum,
                mode=value.selection.policy.mode,
            ),
            options,
        ),
        interaction=True,
        binding=entity_binding(key, value, fallback=False),
    )
    if not value.choices:
        return (native,)
    menu = SelectRealization(
        controls.Select(
            options,
            controls.Action(key, value.selection.policy.mode),
            placeholder,
            value.minimum,
            min(value.maximum, len(options)),
        ),
        summaries=tuple(
            unavailable_choice(
                occurrence.reference,
                Text(choice.label).document(context.localization).plain(),
                selected=True,
                context=context,
            )
            for choice in value.choices
            if not choice.available and choice.ref in previous
        )
        or None,
    )
    if (readonly := readonly_menu(menu, occurrence.reference, context)) is not None:
        return (native, RealizationOffer(occurrence, "entity-choices.readonly", readonly, preference=1))
    fallback = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "entity-choices",
        menu,
        preference=1,
        interaction=True,
        binding=entity_binding(key, value, fallback=True),
    )
    return (native, fallback)


def _choices_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: sem.Choices[Any]) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    key = control_key(occurrence, consume=context.work.consume)
    payload, binding = choice_select(value, key, context, reference=occurrence.reference)
    options = payload.node.options
    if (readonly := readonly_menu(payload, occurrence.reference, context)) is not None:
        return (RealizationOffer(occurrence, "choices.readonly", readonly),)
    offer = RealizationOffer[RenderTargetT, Realization](
        occurrence, "select", payload, interaction=True, binding=binding
    )
    if binding is not None and value.maximum == 1 and options:

        def fragment(start: int, end: int) -> BoundFragment[Realization]:
            # An unavailable selection belongs to the whole menu, independent of the page.
            page = replace(payload.fragment(start, end), summaries=payload.summaries)
            return _single_choice_fragment(page, key, value, occurrence.reference)

        pager = cursor_key(occurrence)
        offer = replace(
            offer,
            fragments=FragmentContract(
                (frozenset({occurrence.reference}),) * len(options),
                tuple(range(1, len(options) + 1)),
                fragment,
                continuations=True,
            ),
            region=RegionContract(
                pager,
                pagination_chrome(
                    pager, occurrence, scope.context, scope.policy.disabled_controls, default_controls=True
                ),
                cursor_key=pager,
                max_units=scope.policy.select_options_per_page,
            ),
        )
    return (offer,)


def action_display(key: str, action: sem.Action[Any], label: str) -> ControlRealization:
    destination = action.destination
    choice = destination.handler if isinstance(destination, sem.Press) else None
    return ControlRealization(
        label,
        controls.Action(key, destination.policy.mode) if isinstance(destination, sem.Press) else destination,
        style=controls.button_style(action.tone, action.emphasis),
        disabled=not action.available,
        emoji=action.emoji,
        selected=choice.selected if isinstance(choice, ChooseChoice) else None,
    )


def action_control_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT],
    value: sem.Action[Any] | sem.Link | sem.FormTrigger[Any] | sem.Toggle[Any],
) -> Offers[RenderTargetT]:
    occurrence, context = scope.occurrence, scope.context
    if scope.adapt_disabled and controls.unavailable_command(value):
        return (
            RealizationOffer(
                occurrence,
                "omit",
                FlowRealization(),
                effects=occurrence.scope_effects((Omission(occurrence.reference),)),
                flow=True,
            ),
        )
    # Wire IDs follow semantic ownership, independently of presentation keys.
    key = control_key(occurrence, consume=context.work.consume)
    label = Text(value.label).document(context.localization).plain()
    binding = None
    form: FormBinding[Any] | None = None
    match value:
        case sem.Toggle():
            on = value.on.value
            state_label = value.on_label if on else value.off_label
            if state_label is None:
                state_label = context.chrome.on if on else context.chrome.off
            label += ": " + Text(state_label).document(context.localization).plain()
            if scope.adapt_disabled and not value.available:
                return (
                    RealizationOffer(
                        occurrence,
                        "readonly",
                        TextRealization((tree.literal(label),)),
                        effects=occurrence.scope_effects((InteractionChange(occurrence.reference, "toggle"),)),
                    ),
                )
            payload = ControlRealization(
                label,
                controls.Action(key, value.on.policy.mode),
                style=controls.button_style(value.tone, sem.Emphasis.NORMAL),
                disabled=not value.available,
                emoji=value.emoji,
            )
            binding = toggle_binding(key, value, label)
        case sem.Action():
            payload = action_display(key, value, label)
            if isinstance(value.destination, sem.Press):
                binding = action_binding(key, value.label, value.destination)
        case sem.FormTrigger():
            if not {Capability.FORMS_MODAL, Capability.FORMS_INLINE}.intersection(context.capabilities):
                return ()
            binding, form = form_binding(key, value, context.capabilities)
            payload = ControlRealization(
                label,
                controls.Action(key, value.mode),
                style=controls.button_style(value.tone, value.emphasis),
                disabled=not value.available,
                emoji=value.emoji,
            )
        case sem.Link():
            if not label.strip() and value.emoji is None:
                label = value.url
            payload = ControlRealization(label, controls.Url(value.url), emoji=value.emoji)
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence, "button", payload, interaction=True, binding=binding, form=form
        ),
    )
