"""Offer realizations and bindings for semantic interaction controls."""

from dataclasses import replace
from itertools import pairwise
from typing import cast

from squid_i18n import tree
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    SemanticRef,
)
from squid_ui.content.text import resolve_text
from squid_ui.interactions import ActionBinding, ActionMode
from squid_ui.interactions.forms import FormBinding
from squid_ui.interactions.ownership import Controlled
from squid_ui.palette import ActionStyle
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    FragmentContract,
    OccurrenceId,
    Placement,
    RealizationOffer,
    RegionContract,
    SemanticOccurrence,
)
from squid_ui.planning.interaction_handlers import (
    ChoiceCommit,
    CloseItem,
    EntityCommit,
    FlipToggle,
    FocusItem,
    GoToDestination,
    ItemCommit,
    NavigationCommit,
    PresentForm,
    SelectChoices,
    SelectDestination,
    SelectEntities,
    SelectEntityFallback,
    ToggleDetails,
)
from squid_ui.planning.interaction_semantics import DisclosureToggle, ItemBack, ItemSummary, NavigationChoice
from squid_ui.planning.offers.navigation import control_key, pagination_chrome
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


def _item_summary_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: ItemSummary[ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence,
            "item-heading",
            TextRealization(
                resolve_text(value.item.label.content, context.localization).nodes, role="heading", level=3
            ),
        ),
    )


def _item_back_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: ItemBack[ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    key = control_key(occurrence, consume=context.work.consume)
    label = "".join(tree.plain(node) for node in resolve_text(context.chrome.back, context.localization).nodes)
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence,
            "item-back",
            ControlRealization(label, controls.Action(key)),
            interaction=True,
            binding=ActionBinding(
                key, CloseItem(ItemCommit(value.items.opened, value.items.key, context.presentation))
            ),
        ),
    )


def _item_branch_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: ItemBranch[RenderTargetT, ContextT]
) -> Offers[RenderTargetT, ContextT]:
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
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence, "item-detail", FlowRealization(), children, flow=True
        ),
    )


def _items_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: sem.Items[RenderTargetT, ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    opened = opened_item(value, context.presentation)
    refs = occurrence.graph.children.get(occurrence.reference, ())
    context.work.consume(len(refs))
    if opened is not None:
        visible = tuple(ref for ref in refs if ref.keys[-1] in (opened, "@back"))
        children = tuple(
            SemanticOccurrence(
                OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
                occurrence.graph,
                ref,
                Placement.FOOTER if ref.keys[-1] == "@back" else occurrence.placement,
                occurrence.origin,
                palette=context.palette,
                enclosing=occurrence.enclosing,
            )
            for ref in visible
        )
        cursor_key = f"{value.key}.{opened}.detail"
        return (
            RealizationOffer[RenderTargetT, ContextT, Realization](
                occurrence,
                "items.opened",
                FlowRealization(),
                children,
                flow=True,
                region=RegionContract(
                    cursor_key,
                    pagination_chrome(occurrence, scope.context, scope.policy.disabled_controls, default_controls=True),
                    cursor_key=cursor_key,
                ),
            ),
        )
    if not value.items:
        return (
            RealizationOffer[RenderTargetT, ContextT, Realization](
                occurrence, "items.empty", FlowRealization(), flow=True
            ),
        )
    key = control_key(occurrence, consume=context.work.consume)
    summaries: list[ReferencedText] = []
    item_options: list[controls.Option] = []
    for item, ref in zip(value.items, refs[:-1], strict=True):
        label = resolve_text(item.label.content, context.localization).nodes
        nodes = label
        if item.summary is not None:
            nodes += (tree.literal(" — "), *resolve_text(item.summary, context.localization).nodes)
        summaries.append(ReferencedText(SemanticRef((*ref.keys, "@summary")), nodes))
        item_options.append(controls.Option("".join(tree.plain(node) for node in label), item.key))
    payload = SelectRealization(
        controls.Select(tuple(item_options), controls.Action(key), "Choose an item"), summaries=tuple(summaries)
    )
    cursor_key = f"{value.key}.items"
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence,
            "items.overview",
            payload,
            interaction=True,
            binding=ActionBinding(key, FocusItem(ItemCommit(value.opened, value.key, context.presentation))),
            fragments=FragmentContract(
                tuple(frozenset({summary.reference}) for summary in summaries),
                tuple(range(1, len(summaries) + 1)),
                payload.fragment,
            ),
            region=RegionContract(
                cursor_key,
                pagination_chrome(occurrence, scope.context, scope.policy.disabled_controls, default_controls=True),
                cursor_key=cursor_key,
                max_units=scope.policy.select_options_per_page,
            ),
        ),
    )


def _disclosure_toggle_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: DisclosureToggle[ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    details = value.details
    open_ = disclosure_state(details, context.presentation)
    key = control_key(occurrence, consume=context.work.consume)
    label = "".join(tree.plain(node) for node in resolve_text(details.summary.content, context.localization).nodes)
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence,
            "disclosure-toggle",
            ControlRealization(label, controls.Action(key)),
            interaction=True,
            binding=ActionBinding(key, ToggleDetails(details, open_, context.presentation)),
        ),
    )


def _details_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: sem.Details[RenderTargetT, ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    open_ = disclosure_state(value, context.presentation)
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
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence, "disclosure", DisclosureRealization(open_), children, flow=True
        ),
    )


def _navigation_choice_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: NavigationChoice[ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    navigation, option = value.navigation, value.option
    current = navigation_current(navigation, context.presentation)
    key = control_key(occurrence, consume=context.work.consume)
    label = "".join(tree.plain(node) for node in resolve_text(option.label, context.localization).nodes)
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence,
            "destination",
            ControlRealization(
                label,
                controls.Action(key),
                style=ActionStyle.PRIMARY if option.key == current else ActionStyle.SECONDARY,
                current=option.key == current,
            ),
            interaction=True,
            binding=ActionBinding(
                key,
                GoToDestination(NavigationCommit(navigation.current, navigation.key, context.presentation), option.key),
                label=option.label,
            ),
        ),
    )


def _navigation_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: sem.Navigation[ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    refs = occurrence.graph.children.get(occurrence.reference, ())
    available = tuple((ref, option) for ref, option in zip(refs, value.options, strict=True) if option.available)
    context.work.consume(len(refs))
    cursor_key = f"{value.key}.destinations"
    contract = RegionContract(
        cursor_key,
        pagination_chrome(occurrence, scope.context, scope.policy.disabled_controls, default_controls=True),
        cursor_key=cursor_key,
    )
    individual = RealizationOffer[RenderTargetT, ContextT, Realization](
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
    current = navigation_current(value, context.presentation)
    key = control_key(occurrence, consume=context.work.consume)
    payload = SelectRealization(
        controls.Select(
            tuple(
                controls.Option(
                    "".join(tree.plain(node) for node in resolve_text(option.label, context.localization).nodes),
                    option.key,
                    default=option.key == current,
                )
                for _, option in available
            ),
            controls.Action(key),
        ),
        navigation=True,
    )
    grouped = RealizationOffer[RenderTargetT, ContextT, Realization](
        occurrence,
        "navigation.grouped",
        payload,
        interaction=True,
        binding=ActionBinding(key, SelectDestination(NavigationCommit(value.current, value.key, context.presentation))),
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


def _choice_rows_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: sem.Choices[ContextT]
) -> Offers[RenderTargetT, ContextT]:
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
    presses = tuple(cast(sem.Action[ContextT], graph.units[ref].value) for ref in refs)
    contract = RegionContract(
        value.key + ".choices",
        pagination_chrome(occurrence, scope.context, scope.policy.disabled_controls),
        cursor_key=value.key + ".choices",
    )
    buttons = RealizationOffer[RenderTargetT, ContextT, Realization](
        occurrence,
        "choices.buttons",
        ActionsRealization(),
        children,
        flow=True,
        region=contract,
        preference_priority=int(value.flexibility),
    )
    button_offers = (
        (buttons,)
        if (
            scope.policy.row_controls is None
            or all(len(row.choices) <= scope.policy.row_controls for row in value.rows)
        )
        and (scope.policy.disabled_controls or all(press.available for press in presses))
        else ()
    )
    previous = value.selection.value
    labels = tuple(
        resolve_text(
            t"{row.label} · {choice.label}" if row.label is not None else choice.label, context.localization
        ).plain()
        for row in value.rows
        for choice in row.choices
    )
    summaries = tuple(
        ReferencedText(ref, (tree.literal(f"[{' ' if choice.available else 'x'}] {label}"),))
        for ref, choice, label in zip(refs, value.choices, labels, strict=True)
    )
    available = tuple(index for index, choice in enumerate(value.choices) if choice.available)
    if not available:
        payload = TextSequenceRealization(summaries)
        return (
            *button_offers,
            RealizationOffer[RenderTargetT, ContextT, Realization](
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
    options = tuple(
        controls.Option(labels[index], value.choices[index].key, default=value.choices[index].key in previous)
        for index in available
    )
    action = control_key(occurrence, consume=context.work.consume)
    commit = SelectChoices(ChoiceCommit(value.selection, previous))
    if value.maximum != 1:
        # Splitting a multiple choice across pages would drop the choices made elsewhere.
        return (
            *button_offers,
            RealizationOffer[RenderTargetT, ContextT, Realization](
                occurrence,
                "choices.select",
                SelectRealization(
                    controls.Select(
                        options, controls.Action(action), min_values=value.minimum, max_values=value.maximum
                    ),
                    summaries=summaries,
                ),
                preference=1,
                preference_priority=int(value.flexibility),
                interaction=True,
                binding=ActionBinding(action, commit, ActionMode.EXCLUSIVE),
            ),
        )
    # Attach unavailable choices to a neighbouring available one. Every menu
    # fragment then keeps its summaries and at least one valid option.
    boundaries = (0, *available[1:], len(refs))

    def fragment(start: int, end: int) -> Realization:
        return SelectRealization(
            controls.Select(options[start:end], controls.Action(action), min_values=value.minimum),
            summaries=summaries[boundaries[start] : boundaries[end]],
        )

    select = RealizationOffer[RenderTargetT, ContextT, Realization](
        occurrence,
        "choices.select",
        fragment(0, len(available)),
        preference=1,
        fragments=FragmentContract(
            tuple(frozenset(refs[start:end]) for start, end in pairwise(boundaries)),
            tuple(range(1, len(available) + 1)),
            fragment,
        ),
        region=replace(contract, max_units=scope.policy.select_options_per_page),
        preference_priority=int(value.flexibility),
        interaction=True,
        binding=ActionBinding(action, commit, ActionMode.EXCLUSIVE),
    )
    return (*button_offers, select)


def _entity_picker_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: sem.EntityPicker[ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    previous = value.selection.value
    key = control_key(occurrence, consume=context.work.consume)
    commit = EntityCommit(value.selection, previous)
    options = tuple(
        controls.Option(
            "".join(tree.plain(node) for node in resolve_text(choice.label, context.localization).nodes),
            choice.ref.encode(),
            "".join(tree.plain(node) for node in resolve_text(choice.description, context.localization).nodes)
            if choice.description is not None
            else None,
            choice.ref in previous,
        )
        for choice in value.choices
        if choice.available
    )
    placeholder = (
        "".join(tree.plain(node) for node in resolve_text(value.placeholder, context.localization).nodes)
        if value.placeholder is not None
        else None
    )
    native = RealizationOffer[RenderTargetT, ContextT, Realization](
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
            ),
            options,
        ),
        interaction=True,
        binding=ActionBinding(key, SelectEntities(commit), ActionMode.EXCLUSIVE),
    )
    if not value.choices:
        return (native,)
    by_key = {choice.ref.encode(): choice.ref for choice in value.choices if choice.available}
    selected = tuple(ref.encode() for ref in previous if ref.encode() in by_key)
    fallback = RealizationOffer[RenderTargetT, ContextT, Realization](
        occurrence,
        "entity-choices",
        SelectRealization(controls.Select(options, controls.Action(key), placeholder, value.minimum, value.maximum)),
        preference=1,
        interaction=True,
        binding=ActionBinding(
            key,
            SelectChoices(ChoiceCommit(Controlled(selected, SelectEntityFallback(commit, by_key)), selected)),
            ActionMode.EXCLUSIVE,
        ),
    )
    return (native, fallback)


def _choices_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT], value: sem.Choices[ContextT] | sem.RoutedChoices
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    previous = value.selected if isinstance(value, sem.RoutedChoices) else value.selection.value
    options = tuple(
        controls.Option(
            "".join(tree.plain(node) for node in resolve_text(choice.label, context.localization).nodes),
            choice.key,
            "".join(tree.plain(node) for node in resolve_text(choice.description, context.localization).nodes)
            if choice.description is not None
            else None,
            choice.key in previous,
        )
        for choice in value.choices
        if choice.available
    )
    key = control_key(occurrence, consume=context.work.consume)
    placeholder = (
        "".join(tree.plain(node) for node in resolve_text(value.placeholder, context.localization).nodes)
        if value.placeholder is not None
        else None
    )
    if isinstance(value, sem.RoutedChoices):
        payload = SelectRealization(
            controls.Select(
                options, controls.Route(value.route_id), placeholder, value.minimum, value.maximum, not value.available
            )
        )
        binding = None
    else:
        payload = SelectRealization(
            controls.Select(
                options, controls.Action(key), placeholder, min_values=value.minimum, max_values=value.maximum
            )
        )
        binding = ActionBinding(
            key,
            SelectChoices(ChoiceCommit(value.selection, previous)),
            ActionMode.EXCLUSIVE,
        )
    offer = RealizationOffer[RenderTargetT, ContextT, Realization](
        occurrence, "select", payload, interaction=True, binding=binding
    )
    if isinstance(value, sem.Choices) and value.maximum == 1 and options:
        cursor_key = f"{value.key}.choices"
        offer = replace(
            offer,
            fragments=FragmentContract(
                (frozenset({occurrence.reference}),) * len(options),
                tuple(range(1, len(options) + 1)),
                payload.fragment,
                continuations=True,
            ),
            region=RegionContract(
                cursor_key,
                pagination_chrome(occurrence, scope.context, scope.policy.disabled_controls, default_controls=True),
                cursor_key=cursor_key,
                max_units=scope.policy.select_options_per_page,
            ),
        )
    return (offer,)


def _action_control_offers[RenderTargetT, ContextT](
    scope: OfferScope[RenderTargetT, ContextT],
    value: sem.Action[ContextT] | sem.RoutedAction | sem.Link | sem.FormTrigger[ContextT] | sem.Toggle[ContextT],
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    # Wire IDs follow semantic ownership, independently of presentation keys.
    key = control_key(occurrence, consume=context.work.consume)
    label = "".join(tree.plain(node) for node in resolve_text(value.label, context.localization).nodes)
    binding = None
    form: FormBinding[ContextT] | None = None
    match value:
        case sem.Toggle():
            on = value.on.value
            state_label = value.on_label if on else value.off_label
            if state_label is None:
                state_label = context.chrome.on if on else context.chrome.off
            label += ": " + "".join(tree.plain(node) for node in resolve_text(state_label, context.localization).nodes)
            payload = ControlRealization(
                label,
                controls.Action(key),
                style=controls.button_style(value.tone, sem.Emphasis.NORMAL),
                disabled=not value.available,
            )
            binding = ActionBinding(key, FlipToggle(value, on), ActionMode.EXCLUSIVE, label=label)
        case sem.Action():
            payload = ControlRealization(
                label,
                controls.Action(key, value.mode),
                style=controls.button_style(value.tone, value.emphasis),
                disabled=not value.available,
            )
            binding = ActionBinding(
                key,
                value.on_trigger,
                value.mode,
                guard=value.guard,
                busy=value.busy,
                label=value.label,
                record=value.record,
            )
        case sem.FormTrigger():
            if not {Capability.FORMS_MODAL, Capability.FORMS_INLINE}.intersection(context.capabilities):
                return ()
            spec = value.spec.adapt(context.capabilities)
            form = FormBinding(
                key, spec, value.on_submit, value.mode, value.label, value.record, unavailable=value.unavailable
            )
            binding = ActionBinding(
                key,
                PresentForm(spec, key, value.on_submit, value.mode, value.label, value.record),
                value.mode,
                guard=value.guard,
                label=value.label,
            )
            payload = ControlRealization(
                label, controls.Action(key, value.mode), style=controls.button_style(value.tone, value.emphasis)
            )
        case sem.RoutedAction():
            payload = ControlRealization(
                label,
                controls.Route(value.route_id),
                style=controls.button_style(value.tone, value.emphasis),
                disabled=not value.available,
            )
        case sem.Link():
            payload = ControlRealization(label, controls.Url(value.url))
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence, "button", payload, interaction=True, binding=binding, form=form
        ),
    )
