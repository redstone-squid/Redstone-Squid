"""Offer realizations for semantic content and layout containers."""

from dataclasses import replace
from datetime import UTC
from typing import Any, Literal

from squid_i18n import tree
from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    Alternatives,
    FidelityEffect,
    Omission,
    Replacement,
    SemanticRef,
    Shortening,
    TextPresentation,
)
from squid_ui.content.text import Text, timestamp_text
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions import ActionBinding, ActionMode
from squid_ui.native import NativeTraits, NativeValue
from squid_ui.pages import Continuation
from squid_ui.paths import Position, encode
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    FragmentContract,
    OccurrenceId,
    OfferDiscovery,
    Placement,
    RealizationOffer,
    RegionContract,
    SemanticOccurrence,
)
from squid_ui.planning.composition_input import RootRegion
from squid_ui.planning.control_bindings import action_binding
from squid_ui.planning.interaction_handlers import (
    RouteSelection,
)
from squid_ui.planning.offers.navigation import cursor_key, grouped_control_key, pagination_chrome
from squid_ui.planning.offers.policy import Offers, OfferScope
from squid_ui.planning.pagination.navigation import NavigationActions
from squid_ui.planning.realizations import (
    ActionsRealization,
    ClusterRealization,
    DownloadRealization,
    FieldRealization,
    FieldsRealization,
    FigureRealization,
    FlowRealization,
    ImageRealization,
    MetricRealization,
    PanelRealization,
    ProgressRealization,
    Realization,
    ReferencedText,
    RowRealization,
    SelectRealization,
    StatusRealization,
    TableForm,
    TableRealization,
    TableRecord,
    TextRealization,
    TextSequenceRealization,
    TimeRealization,
)
from squid_ui.planning.semantic_correspondence import SourceScope, check_alternative
from squid_ui.planning.semantic_index import StructuralGroup
from squid_ui.planning.structure import resolve_accent
from squid_ui.planning.text_presentations import (
    UnsupportedText,
    _unsupported,
    resolve_presentation_text,
    retained_length,
    slice_text,
    text_fragments,
)


def _fallback_content_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.FallbackContent[RenderTargetT, Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    refs = occurrence.graph.children[occurrence.reference]
    primary = refs[0]
    sources = (
        occurrence.origin.references(primary) if occurrence.origin is not None else occurrence.graph.atoms(primary)
    )
    context.work.consume(len(sources) + len(refs))
    effects = tuple(Replacement(source) for source in sorted(sources or {primary}, key=SemanticRef.order))
    return tuple(
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            f"fallback-{index}",
            FlowRealization(),
            (
                SemanticOccurrence(
                    OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
                    occurrence.graph,
                    ref,
                    occurrence.placement,
                    occurrence.origin,
                    palette=context.palette,
                    enclosing=occurrence.enclosing,
                ),
            ),
            effects=effects if index else (),
            preference=index,
            flow=True,
            forms=((occurrence.reference, index),) if index else (),
        )
        for index, ref in enumerate(refs)
    )


def _optional_content_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: adaptations.OptionalContent[RenderTargetT, Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    ref = occurrence.graph.children[occurrence.reference][0]
    child = SemanticOccurrence(
        OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
        occurrence.graph,
        ref,
        occurrence.placement,
        occurrence.origin,
        palette=context.palette,
        enclosing=occurrence.enclosing,
    )
    sources = sorted(occurrence.sources, key=SemanticRef.order)
    context.work.consume(len(sources))
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence, "retain", FlowRealization(), (child,), flow=True, preference_priority=value.importance
        ),
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "omit",
            FlowRealization(),
            effects=tuple(Omission(source) for source in sources),
            preference=1,
            flow=True,
            preference_priority=value.importance,
        ),
    )


def _alternatives_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: Alternatives[RenderTargetT, Any]
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    choices: list[RealizationOffer[RenderTargetT, Realization]] = []
    place = occurrence.graph.units[occurrence.reference].place
    within = replace(place, path=(*place.path, Position("presentation")))
    for choice in value.choices:
        context.work.consume()
        if not choice.requires <= context.capabilities:
            continue
        checked = check_alternative(value, choice, within=within, consume=context.work.consume)
        origin = SourceScope(checked, occurrence.reference, occurrence.origin)
        root = next(ref for ref, unit in checked.presentation.units.items() if unit.parent is None)
        child = SemanticOccurrence(
            OccurrenceId((*occurrence.identity.path, Position("presentation"))),
            checked.presentation,
            root,
            occurrence.placement,
            origin,
            palette=context.palette,
            enclosing=occurrence,
        )
        effects = tuple(
            replace(effect, source=source)
            for effect in choice.fidelity.effects
            for source in sorted(origin.source_references(checked.source.resolve(effect.source)), key=SemanticRef.order)
        )
        choices.append(
            RealizationOffer[RenderTargetT, Realization](
                occurrence,
                choice.key,
                FlowRealization(),
                (child,),
                effects,
                choice.preference,
                flow=True,
                preference_priority=value.priority,
                forms=((occurrence.reference, choice.key),),
            )
        )
    return tuple(choices)


def _list_sequence(
    scope: OfferScope[Any], value: sem.List, items: tuple[ReferencedText, ...], *, fixed: bool
) -> tuple[TextSequenceRealization, FragmentContract | None, tuple[int, ...]]:
    """Lay out list items as one text sequence and say where pages may end.

    An item longer than half the text capacity continues over several fragments. With
    `fixed`, pages end only after each full group; otherwise after any item.
    """
    per = value.group_size or value.page_size
    required: list[int] = []
    expanded: list[ReferencedText] = []
    capacity = scope.text_capacity
    for index, item in enumerate(items):
        if capacity is not None and (length := _length(item)) > capacity // 2:
            size = max(1, min(256, capacity // 8))
            scope.context.work.consume(1 + length // size)
            expanded.extend(
                replace(
                    item,
                    nodes=nodes,
                    prefix=item.prefix if index == 0 else "",
                    continuation=index > 0,
                )
                for index, nodes in enumerate(text_fragments(item.nodes, size))
            )
        else:
            expanded.append(item)
        if per is not None and (index + 1) % per == 0:
            required.append(len(expanded))
    payload = TextSequenceRealization(tuple(expanded), list_ordered=value.ordered if value.markers else None)
    units = tuple(frozenset({item.reference}) for item in expanded)
    legal_ends = tuple(dict.fromkeys((*required, len(expanded)))) if fixed else tuple(range(1, len(expanded) + 1))
    fragments = FragmentContract(units, legal_ends, payload.fragment, continuations=True) if expanded else None
    return payload, fragments, tuple(required)


# Below this many characters a list item says too little to be worth keeping.
_SHORTEST_LIST_ITEM = 8


def _length(item: ReferencedText) -> int:
    return sum(len(tree.plain(node)) for node in item.nodes)


def _shortened_items(
    items: tuple[ReferencedText, ...], budget: int, keep: Literal["head", "tail"]
) -> tuple[tuple[ReferencedText, ...], tuple[Shortening, ...]]:
    """Cut each item longer than `budget` at its nearest legal end, marked with an ellipsis."""
    shortened: list[ReferencedText] = []
    effects: list[Shortening] = []
    for item in items:
        length = _length(item)
        if length <= budget or _unsupported(item.nodes):
            shortened.append(item)
            continue
        retained = retained_length(item.nodes, budget, keep)
        marker = (tree.literal("…"),)
        nodes = (
            (*slice_text(item.nodes, 0, retained), *marker)
            if keep == "head"
            else (*marker, *slice_text(item.nodes, 0, retained, from_end=True))
        )
        shortened.append(replace(item, nodes=nodes))
        effects.append(Shortening(item.reference, retained, keep))
    return tuple(shortened), tuple(effects)


def _fixed_group_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT],
    value: sem.List,
    items: tuple[ReferencedText, ...],
    complete: RealizationOffer[RenderTargetT, Realization],
) -> tuple[RealizationOffer[RenderTargetT, Realization], ...]:
    """Offer a fixed group whole, then with shorter items, then split when the list allows it.

    Shorter items need a `Truncated` ancestor. Each step cuts every long item to three
    quarters of the previous step's length. The split is withheld while the planner
    preserves content, so a message spread gets the first chance to fit the group.
    """
    offers = [complete]
    occurrence, context = scope.occurrence, scope.context
    lengths = [_length(item) for item in items]
    longest, total = max(lengths), sum(lengths)
    if (keep := scope.keep) is not None and scope.text_capacity is not None:
        budget = longest
        while (budget := budget * 3 // 4) >= _SHORTEST_LIST_ITEM:
            context.work.consume(len(items))
            shortened, effects = _shortened_items(items, budget, keep)
            if not effects:
                continue
            payload, fragments, _ = _list_sequence(scope, value, shortened, fixed=True)
            offers.append(
                replace(
                    complete,
                    key=f"shorten-{budget}",
                    payload=payload,
                    fragments=fragments,
                    preference=complete.preference + total - sum(_length(item) for item in shortened),
                    effects=(*complete.effects, *occurrence.scope_effects(effects)),
                )
            )
    if value.split_footer is not None and not context.preserve_content:
        payload, fragments, _ = _list_sequence(scope, value, items, fixed=False)
        assert complete.region is not None
        offers.append(
            replace(
                complete,
                key="split",
                payload=payload,
                fragments=fragments,
                preference=complete.preference + total + 1,
                region=replace(
                    complete.region,
                    chrome=pagination_chrome(
                        cursor_key(occurrence),
                        occurrence,
                        context,
                        scope.policy.disabled_controls,
                        page_footer=value.split_footer,
                        continuation=value.page.controls if isinstance(value.page, Continuation) else None,
                    ),
                    required_ends=(),
                ),
            )
        )
    return tuple(offers)


def _list_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.List
) -> tuple[RealizationOffer[RenderTargetT, Realization], ...]:
    occurrence = scope.occurrence
    context = scope.context
    fixed = value.group_size is not None
    items = tuple(
        ReferencedText(
            ref,
            item.content.document(context.localization).nodes,
            (f"{index + 1}. " if value.ordered else "• ") if value.markers else "",
            ordinal=index + 1,
        )
        for index, (ref, item) in enumerate(
            zip(occurrence.graph.children.get(occurrence.reference, ()), value.items, strict=True)
        )
    )
    payload, fragments, required = _list_sequence(scope, value, items, fixed=fixed)
    contract = RegionContract(
        cursor_key(occurrence),
        pagination_chrome(
            cursor_key(occurrence),
            occurrence,
            scope.context,
            scope.policy.disabled_controls,
            continuation=value.page.controls if isinstance(value.page, Continuation) else None,
        ),
        owner=value.page,
        cursor_key=f"{cursor_key(occurrence)}.{value.page.revision}"
        if isinstance(value.page, Continuation)
        else cursor_key(occurrence),
        required_ends=required,
    )
    complete = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "lines" if value.flows else "text-pages",
        payload,
        fragments=fragments,
        region=None if value.flows else contract,
        # Like a field, a list with fallbacks yields according to their importance.
        preference_priority=max((item.importance for item in value.items if item.fallbacks), default=None),
    )
    # Like field fallbacks, item fallbacks need no permission: the author wrote them.
    stepped = [complete]
    levels = [0] * len(items)
    while eligible := [index for index, item in enumerate(value.items) if levels[index] < len(item.fallbacks)]:
        context.work.consume(len(items))
        largest = max(eligible, key=lambda index: (_length(items[index]), -index))
        nodes = value.items[largest].fallbacks[levels[largest]].document(context.localization).nodes
        levels[largest] += 1
        items = (*items[:largest], replace(items[largest], nodes=nodes), *items[largest + 1 :])
        payload, fragments, required = _list_sequence(scope, value, items, fixed=fixed)
        stepped.append(
            replace(
                complete,
                key=f"fallback-{len(stepped)}",
                payload=payload,
                fragments=fragments,
                region=None if value.flows else replace(contract, required_ends=required),
                preference=len(stepped),
                effects=occurrence.scope_effects(
                    tuple(Replacement(item.reference) for index, item in enumerate(items) if levels[index])
                ),
                forms=tuple((item.reference, levels[index]) for index, item in enumerate(items) if levels[index]),
            )
        )
    full = stepped[-1]
    if fixed and items:
        return (*stepped[:-1], *_fixed_group_offers(scope, value, items, full))
    if fixed or not scope.spill or not items:
        return tuple(stepped)
    per = value.page_size
    order = sorted(range(len(items)), key=lambda index: (value.items[index].importance, -index))
    spilled_lists = stepped
    for count in range(1, len(items) + 1):
        context.work.consume(len(items))
        omitted = set(order[:count])
        retained = tuple(item for index, item in enumerate(items) if index not in omitted)
        shortened_sequence = replace(
            payload,
            items=retained,
            notice=Text(context.chrome.and_n_more(count)).document(context.localization).nodes,
        )
        spilled_lists.append(
            replace(
                full,
                key=f"spill-{count}",
                payload=shortened_sequence,
                preference=full.preference + count,
                effects=occurrence.scope_effects(
                    tuple(
                        Omission(item.reference) if index in omitted else Replacement(item.reference)
                        for index, item in enumerate(items)
                        if index in omitted or levels[index]
                    )
                ),
                fragments=FragmentContract(
                    tuple(frozenset({item.reference}) for item in retained),
                    tuple(range(1, len(retained) + 1)),
                    shortened_sequence.fragment,
                )
                if retained
                else None,
                region=replace(
                    contract, required_ends=tuple(range(per, len(retained) + 1, per)) if per is not None else ()
                )
                if not value.flows
                else None,
            )
        )
    spilled_lists.append(
        replace(
            spilled_lists[-1],
            key="spill-empty",
            payload=replace(payload, items=(), notice=()),
            preference=full.preference + len(items) + 1,
        )
    )
    return tuple(spilled_lists)


def _text_presentation_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: TextPresentation
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    if occurrence.origin is None:
        message = "source-referenced text must belong to a checked alternative"
        raise LayoutInvariantError(message)
    resolved = resolve_presentation_text(
        occurrence.origin.checked, occurrence.reference, localization=context.localization
    )
    if isinstance(resolved, UnsupportedText):
        return ()
    return (
        RealizationOffer[RenderTargetT, Realization](occurrence, "text", TextRealization(resolved.nodes, resolved)),
    )


def _metric_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: sem.Metric) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    label = Text(value.label).document(context.localization).nodes
    rendered = f"{value.value}{' ' + value.unit if value.unit is not None else ''}"
    named = any(tree.plain(node).strip() for node in label)
    nodes = (
        (
            tree.Node("strong", children=(*label, tree.literal(":")), tag="strong", markup="**"),
            tree.literal(" " + rendered),
        )
        if named
        else (tree.literal(rendered),)
    )
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence, "metric", MetricRealization(nodes, label=label if named else (), value=rendered)
        ),
    )


def timestamp_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT],
    value: sem.Timestamp | sem.ZonedTimestamp,
    *,
    native_prefix: str | None = None,
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    label = () if value.label is None else Text(value.label).document(context.localization).nodes
    if isinstance(value, sem.Timestamp):
        instant = value.instant
        style = sem.TimeStyle(value.style)
        timestamp = timestamp_text(instant, style=style.value)
        time_nodes = timestamp.document(context.localization).nodes
        display = instant.isoformat()
        timezone = None
    else:
        instant = value.value.instant
        style = None
        display = value.value.isoformat()
        time_nodes = (tree.literal(display),)
        timezone = value.value.timezone
    prefix = (
        (tree.Node("strong", children=(*label, tree.literal(":")), tag="strong", markup="**"), tree.literal(" "))
        if label
        else ()
    )
    if native_prefix is not None:
        prefix = Text(native_prefix).document(context.localization).nodes
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "time",
            TimeRealization(
                (*prefix, *time_nodes),
                instant=instant.astimezone(UTC),
                display=display,
                style=style,
                timezone=timezone,
                prefix=prefix,
                native_prefix=native_prefix,
            ),
        ),
    )


def _status_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: sem.Status) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    nodes = (tree.literal(value.tone.status_marker), *Text(value.content).document(context.localization).nodes)
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "status",
            StatusRealization(
                nodes,
                colour=context.palette.tone(value.tone),
                tone=value.tone.base.value,
                emphasis=value.emphasis.value,
            ),
        ),
    )


def _progress_bar_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.ProgressBar
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    label = (
        "".join(tree.plain(node) for node in Text(value.label).document(context.localization).nodes)
        if value.label is not None
        else None
    )
    # Text-only targets retain the authored quantities, not just a rounded percentage.
    text = f"{label}: " if label is not None else ""
    ratio = value.value / value.maximum
    # Rounding must not show unfinished work as complete.
    complete = value.value == value.maximum
    percent = 100 if complete else min(99, round(ratio * 100))
    filled = 10 if complete else min(9, round(ratio * 10))
    text += f"{value.value}/{value.maximum} {'█' * filled}{'░' * (10 - filled)} {percent}%"
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "progress",
            ProgressRealization(
                (tree.literal(text),), value=value.value, maximum=value.maximum, label=label, percent=percent
            ),
        ),
    )


def _text_block_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT], value: sem.Heading | sem.Note | sem.Code | sem.Quote
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    payload = TextRealization(Text(value.content).document(context.localization).nodes)
    if isinstance(value, sem.Heading):
        payload = replace(payload, role="heading", level=value.level)
    elif isinstance(value, sem.Note):
        # Empty localized notes have no visible content or layout cost. In particular,
        # they must not become a standalone Discord subtext marker.
        if not any(tree.plain(node).strip() for node in payload.nodes):
            return (
                RealizationOffer[RenderTargetT, Realization](occurrence, "empty-note", FlowRealization(), flow=True),
            )
        payload = replace(payload, role="note")
    elif isinstance(value, sem.Code):
        payload = replace(payload, role="code", language=value.language, colored=tree.has_color(payload.nodes))
    else:
        if value.attribution is not None:
            payload = replace(
                payload,
                nodes=(
                    *payload.nodes,
                    tree.literal(" — "),
                    *Text(value.attribution).document(context.localization).nodes,
                ),
            )
        payload = replace(payload, role="quote")
    return scope.text_offers(
        RealizationOffer[RenderTargetT, Realization](occurrence, "text", payload),
        payload,
        priority=value.importance
        if isinstance(value, sem.Heading | sem.Note | sem.Code)
        else adaptations.Importance.NORMAL,
    )


def _field_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: sem.Field) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    label = value.label.document(context.localization).nodes
    separator = (tree.literal(": "),) if any(tree.plain(node).strip() for node in label) else ()
    effects = occurrence.scope_effects((Replacement(SemanticRef((*occurrence.reference.keys, "value"))),))
    context.work.consume(1 + len(value.fallbacks))
    return tuple(
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "field" if index == 0 else f"field-fallback-{index}",
            FieldRealization((*label, *separator, *nodes), label=label, value=nodes),
            effects=effects if index else (),
            preference=index,
            preference_priority=value.importance if value.fallbacks else None,
            forms=((occurrence.reference, index),) if index else (),
        )
        for index, content in enumerate((value.value, *value.fallbacks))
        for nodes in (content.document(context.localization).nodes,)
    )


def line_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT],
    items: tuple[ReferencedText, ...],
    separator: str,
    priority: int = adaptations.Importance.NORMAL,
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    # Spilling outranks cutting.
    spill = scope.spill
    keep = None if spill else scope.keep

    def line_payload(lines: tuple[ReferencedText, ...]) -> TextRealization:
        return TextRealization(
            tuple(
                node
                for index, item in enumerate(lines)
                for node in (
                    *((tree.literal(separator),) if index else ()),
                    *item.nodes,
                )
            )
        )

    payload = line_payload(items)
    # Inside a pager each entry is a page unit, and a long entry continues on the next page.
    units: list[ReferencedText] = []
    lengths = tuple(map(_length, items))
    for item, length in zip(items, lengths, strict=True):
        if scope.text_capacity is not None and length > scope.text_capacity // 2:
            size = max(1, min(256, scope.text_capacity // 8))
            context.work.consume(1 + length // size)
            units.extend(
                replace(item, nodes=nodes, continuation=index > 0)
                for index, nodes in enumerate(text_fragments(item.nodes, size))
            )
        else:
            units.append(item)
    sequence = TextSequenceRealization(tuple(units), separator=separator)
    full = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "lines",
        payload,
        fragments=FragmentContract(
            tuple(frozenset({item.reference}) for item in units),
            tuple(range(1, len(units) + 1)),
            sequence.fragment,
            continuations=True,
        )
        if units
        else None,
        preference_priority=priority,
    )
    if keep is not None:
        discovered = scope.text_offers(full, payload, keep, priority)
        if isinstance(discovered, OfferDiscovery):
            return discovered
        total = sum(lengths) + max(0, len(items) - 1) * len(separator)
        shortened_lines: list[RealizationOffer[RenderTargetT, Realization]] = []
        for offer in discovered:
            operation = offer.payload.shortening if isinstance(offer.payload, TextRealization) else None
            if operation is None:
                shortened_lines.append(offer)
                continue
            start, end = (0, operation.max_chars) if operation.keep == "head" else (total - operation.max_chars, total)
            offset = 0
            line_effects: list[Shortening] = []
            context.work.consume(len(items))
            for item, length in zip(items, lengths, strict=True):
                retained = max(0, min(end, offset + length) - max(start, offset))
                if retained < length:
                    line_effects.append(Shortening(item.reference, retained, operation.keep))
                offset += length + len(separator)
            shortened_lines.append(replace(offer, effects=occurrence.scope_effects(tuple(line_effects))))
        return tuple(shortened_lines)
    if not spill or not items:
        return (full,)
    offers = [full]
    for removed in range(1, len(items) + 1):
        retained = items[: len(items) - removed]
        context.work.consume(len(items))
        content = line_payload(retained).nodes
        content = (
            *content,
            *((tree.literal(separator),) if content else ()),
            *Text(context.chrome.and_n_more(removed)).document(context.localization).nodes,
        )
        offers.append(
            replace(
                full,
                key=f"spill-{removed}",
                payload=TextRealization(content),
                effects=occurrence.scope_effects(tuple(Omission(item.reference) for item in items[len(retained) :])),
                preference=removed,
                fragments=None,
            )
        )
    offers.append(replace(offers[-1], key="spill-empty", payload=TextRealization(()), preference=len(items) + 1))
    return tuple(offers)


def paragraph_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: sem.Paragraph) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    payload = TextRealization(Text(value.content).document(context.localization).nodes)
    return scope.text_offers(
        RealizationOffer[RenderTargetT, Realization](occurrence, "text", payload),
        payload,
        priority=value.importance,
    )


def container_offers[RenderTargetT](
    scope: OfferScope[RenderTargetT],
    value: sem.Group[RenderTargetT, Any]
    | sem.ChoiceWindow[Any]
    | sem.Stack[RenderTargetT, Any]
    | sem.Section[RenderTargetT, Any]
    | sem.Article[RenderTargetT, Any]
    | sem.Aside[RenderTargetT, Any]
    | sem.Fields
    | sem.Media
    | sem.Figure
    | sem.Cluster[RenderTargetT, Any]
    | sem.Themed[RenderTargetT, Any]
    | sem.Actions[Any]
    | sem.ActionRow[Any]
    | adaptations.Truncated[RenderTargetT, Any]
    | adaptations.Spilled[RenderTargetT, Any]
    | adaptations.BestEffort[RenderTargetT, Any]
    | adaptations.Intact[RenderTargetT, Any]
    | sem.Paginated[RenderTargetT, Any]
    | adaptations.Paged[RenderTargetT, Any]
    | adaptations.Budgeted[RenderTargetT, Any]
    | NativeValue
    | StructuralGroup
    | adaptations.Unbreakable[RenderTargetT, Any]
    | adaptations.KeepWithNext[RenderTargetT, Any],
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    refs = occurrence.graph.children.get(occurrence.reference, ())
    context.work.consume(len(refs))
    effects: tuple[FidelityEffect, ...] = ()
    # Generated navigation already omits unavailable movements. Record any
    # unavailable commands removed from an authored row as fidelity losses.
    navigation = isinstance(value, NavigationActions) and not scope.policy.disabled_controls
    if navigation or (scope.adapt_disabled and isinstance(value, sem.Actions | sem.ActionRow)):
        hidden = tuple(ref for ref in refs if controls.unavailable_command(occurrence.graph.units[ref].value))
        if hidden:
            excluded = set(hidden)
            refs = tuple(ref for ref in refs if ref not in excluded)
            if not navigation:
                effects = occurrence.scope_effects(tuple(Omission(ref) for ref in hidden))
    children = tuple(
        SemanticOccurrence(
            OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
            occurrence.graph,
            ref,
            Placement.HEADER
            if (isinstance(value, RootRegion) and NativeTraits.of(occurrence.graph.units[ref].value).content_axis)
            else occurrence.graph.units[ref].placement or occurrence.placement,
            occurrence.origin,
            palette=context.palette,
            enclosing=occurrence.enclosing,
        )
        for ref in refs
    )
    if isinstance(value, sem.Section | sem.Article):
        payload = PanelRealization(
            resolve_accent(value.accent, context.palette),
            framed=scope.policy.panels and (scope.policy.nested_panels or not scope.inside_panel),
            thumbnail=value.thumbnail,
            heading="".join(
                tree.plain(node) for node in Text(value.heading.content).document(context.localization).nodes
            )
            if value.heading is not None
            else "",
            kind=("section" if value.heading is not None else "block") if isinstance(value, sem.Section) else "article",
        )
    elif isinstance(value, sem.Aside):
        payload = PanelRealization(
            context.palette.tone(value.tone),
            framed=scope.policy.panels and (scope.policy.nested_panels or not scope.inside_panel),
            kind="aside",
            tone=value.tone.base.value,
        )
    elif isinstance(value, sem.ActionRow) and children:
        payload = RowRealization()
    elif isinstance(value, sem.Actions):
        authored = occurrence.graph.children.get(occurrence.reference, ())
        start = len(authored) - sum(group.size for group in value.more)
        more = []
        for group in value.more:
            members = frozenset(authored[start : start + group.size]).intersection(refs)
            start += group.size
            if members:
                label = None if group.label is None else Text(group.label).document(context.localization).plain()
                more.append((label, members))
        folds = 1 < sum(len(members) for _, members in more) <= (scope.policy.overflow_items or 0)
        payload = ActionsRealization(more=tuple(more) if folds else ())
    elif isinstance(value, sem.Fields):
        payload = FieldsRealization()
    elif isinstance(value, sem.Figure):
        payload = FigureRealization(value.caption is not None)
    elif isinstance(value, sem.Cluster):
        payload = ClusterRealization()
    else:
        payload = FlowRealization()
    region = None
    if isinstance(value, sem.Paginated | adaptations.Paged):
        region = RegionContract(
            cursor_key(occurrence),
            pagination_chrome(
                cursor_key(occurrence),
                occurrence,
                scope.context,
                scope.policy.disabled_controls,
                value.footer if isinstance(value, adaptations.Paged) else None,
                controls=value.controls if isinstance(value, adaptations.Paged) else None,
                continuation=value.page.controls if isinstance(value.page, Continuation) else None,
            ),
            value.chars if isinstance(value, adaptations.Paged) else None,
            value.min_fill if isinstance(value, adaptations.Paged) else 0,
            value.widows if isinstance(value, adaptations.Paged) else 1,
            value.page,
            f"{cursor_key(occurrence)}.{value.page.revision}"
            if isinstance(value.page, Continuation)
            else cursor_key(occurrence),
            per=value.page_size,
        )
    container = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "container",
        payload,
        children,
        effects=effects,
        flow=not (isinstance(value, adaptations.Unbreakable | sem.Figure | sem.ActionRow)),
        keep_with_next=isinstance(value, adaptations.KeepWithNext),
        region=region,
        preference_priority=int(value.flexibility) if isinstance(value, sem.Actions) else None,
    )
    if isinstance(value, sem.Fields) and scope.spill and value.fields:
        order = sorted(range(len(children)), key=lambda index: (value.fields[index].importance, -index))
        spilled_fields = [container]
        for count in range(1, len(children) + 1):
            context.work.consume(len(children))
            omitted = set(order[:count])
            spilled_fields.append(
                replace(
                    container,
                    key=f"spill-{count}",
                    children=tuple(child for index, child in enumerate(children) if index not in omitted),
                    payload=FieldsRealization(
                        Text(context.chrome.and_n_more(count)).document(context.localization).nodes
                    ),
                    preference=count,
                    effects=occurrence.scope_effects(
                        tuple(Omission(child.reference) for index, child in enumerate(children) if index in omitted)
                    ),
                )
            )
        spilled_fields.append(
            replace(spilled_fields[-1], key="spill-empty", payload=FieldsRealization(), preference=len(children) + 1)
        )
        return tuple(spilled_fields)
    if isinstance(value, sem.Actions) and value.overflow != sem.ControlOverflow.WRAP:
        presses = tuple(
            (ref, item, press)
            for ref, item in zip(occurrence.graph.children.get(occurrence.reference, ()), value.items, strict=True)
            if isinstance(item, sem.Action)
            and isinstance(press := item.destination, sem.Press)
            and item.available
            and (
                item.allow_grouping
                if item.allow_grouping is not None
                else item.emphasis != sem.Emphasis.STRONG and item.tone.base in (sem.Tone.NEUTRAL, sem.Tone.INFO)
            )
        )
        eligible = tuple(item for _, item, _ in presses)
        if eligible and (len(eligible) > 1 or value.overflow == sem.ControlOverflow.MENU_FIRST):
            key = grouped_control_key(occurrence)
            routes = {
                encode(ref.keys[-1]): action_binding(encode(ref.keys[-1]), item.label, press)
                for ref, item, press in presses
            }
            options = tuple(
                controls.Option(
                    "".join(tree.plain(node) for node in Text(item.label).document(context.localization).nodes),
                    encode(ref.keys[-1]),
                    emoji=item.emoji,
                )
                for ref, item, _ in presses
            )
            grouped = RealizationOffer[RenderTargetT, Realization](
                occurrence,
                "actions.grouped",
                SelectRealization(controls.Select(options, controls.Action(key))),
                children=tuple(child for child in children if child.graph.units[child.reference].value not in eligible),
                interaction=True,
                binding=ActionBinding(key, RouteSelection(routes), ActionMode.EXCLUSIVE, routes=routes),
                effects=effects,
                preference=0 if value.overflow == sem.ControlOverflow.MENU_FIRST else 1,
                preference_priority=int(value.flexibility),
            )
            select_limit = scope.policy.select_options_per_page or 25
            if len(children) > select_limit:
                pager = cursor_key(occurrence)
                contract = RegionContract(
                    pager,
                    pagination_chrome(
                        pager, occurrence, scope.context, scope.policy.disabled_controls, default_controls=True
                    ),
                    cursor_key=pager,
                )
                container = replace(container, region=contract)
                if len(eligible) > select_limit and len(eligible) != len(children):
                    return (container,)
                if len(eligible) == len(children):
                    payload = SelectRealization(controls.Select(options, controls.Action(key)))
                    grouped = replace(
                        grouped,
                        fragments=FragmentContract(
                            tuple(child.sources for child in children),
                            tuple(range(1, len(eligible) + 1)),
                            payload.fragment,
                        ),
                        region=replace(contract, max_units=scope.policy.select_options_per_page),
                    )
            return (
                (replace(container, preference=1), grouped)
                if value.overflow == sem.ControlOverflow.MENU_FIRST
                else (container, grouped)
            )
    return (container,)


def _table_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: sem.Table) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    table_forms = scope.policy.table_forms
    context.work.consume(len(value.columns.columns))
    prefix = occurrence.reference.keys
    columns = tuple(
        ReferencedText(
            SemanticRef((*prefix, "columns", Position("column", i) if column.key is None else column.key)),
            column.heading.document(context.localization).nodes,
        )
        for i, column in enumerate(value.columns.columns)
    )
    rows: list[TableRecord] = []
    for i, row in enumerate(value.rows):
        context.work.consume(1 + len(row.cells))
        row_ref = SemanticRef((*prefix, "rows", Position("row", i) if row.key is None else row.key))
        cells = tuple(
            ReferencedText(
                SemanticRef((*row_ref.keys, column.reference.keys[-1])),
                cell.document(context.localization).nodes,
            )
            for column, cell in zip(columns, row.cells, strict=True)
        )
        rows.append(TableRecord(row_ref, cells))
    preferred = table_forms[0] if table_forms else None
    if value.display == sem.TableDisplay.TABULAR:
        preferred = TableForm.NATIVE
    elif value.display == sem.TableDisplay.RECORDS:
        preferred = TableForm.RECORDS
    elif value.display == sem.TableDisplay.MATRIX:
        preferred = TableForm.MATRIX
        table_forms = (TableForm.MATRIX,) if TableForm.MATRIX in table_forms else ()
    offers: list[RealizationOffer[RenderTargetT, Realization]] = []
    records = tuple(rows)
    units = tuple(frozenset(cell.reference for cell in row.cells) for row in records)
    repeated = frozenset(column.reference for column in columns)
    ends = tuple(range(1, len(records) + 1))
    for index, form in enumerate(table_forms):
        payload = TableRealization(columns, records, form)
        fragments = FragmentContract[Realization](units, ends, payload.fragment, repeated) if records else None
        offers.append(
            RealizationOffer[RenderTargetT, Realization](
                occurrence,
                form.value,
                payload,
                preference=0 if form == preferred else index + 1,
                fragments=fragments,
            )
        )
    return tuple(offers)


def _media_item_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: sem.MediaItem) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    description = (
        "".join(tree.plain(node) for node in Text(value.description).document(context.localization).nodes)
        if value.description is not None
        else ""
    )
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence, "image", ImageRealization(value.source, description, value.spoiler)
        ),
    )


def _download_offers[RenderTargetT](scope: OfferScope[RenderTargetT], value: sem.Download) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    payload = DownloadRealization(
        value.asset,
        Text(value.label if value.label is not None else context.chrome.download).document(context.localization).nodes,
        Text(value.description).document(context.localization).nodes if value.description is not None else (),
        value.spoiler,
    )
    return (RealizationOffer[RenderTargetT, Realization](occurrence, "download", payload),)
