"""Offer realizations for explicitly authored primitive nodes."""

from dataclasses import replace
from typing import cast

from squid_i18n import tree
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    Omission,
    Shortening,
)
from squid_ui.content.text import resolve_text
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import DiscordAxis
from squid_ui.ext.discord.planning.native import CardSlot, _timestamp_offers
from squid_ui.ext.discord.planning.native_extensions import ComposableExtension
from squid_ui.ext.discord.planning.policy import DiscordOfferScope
from squid_ui.ext.discord.planning.realizations import (
    CardRealization,
    ClassicContentRealization,
    FileRealization,
    GalleryRealization,
    NativeSectionRealization,
    OpaqueRealization,
    SeparatorRealization,
    ThumbnailRealization,
)
from squid_ui.ext.discord.primitives import nodes as primitive
from squid_ui.native import NativeValue
from squid_ui.planning.composition import (
    DiscoveryCompletion,
    FragmentContract,
    OccurrenceId,
    OfferDiscovery,
    RealizationOffer,
    ResourceIdentity,
    SemanticOccurrence,
    SharedUse,
)
from squid_ui.planning.offers.navigation import (
    control_key,
    navigation_candidate,
)
from squid_ui.planning.offers.policy import Offers
from squid_ui.planning.realizations import (
    ActionsRealization,
    FlowRealization,
    PanelRealization,
    Realization,
    ReferencedText,
    RowRealization,
    TextRealization,
    TextSequenceRealization,
)
from squid_ui.planning.resources import EMPTY_COST
from squid_ui.planning.semantic_correspondence import interaction
from squid_ui.planning.semantic_index import UnsupportedSemanticError
from squid_ui.planning.text_presentations import (
    slice_text,
    text_fragments,
)
from squid_ui.target_types import Axis


def _lines_offers[RenderTargetT, ContextT](
    scope: DiscordOfferScope[RenderTargetT, ContextT], value: primitive.Lines
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_controls:
        return ()
    # Spilling outranks cutting.
    spill = scope.spill
    keep = None if spill else scope.keep
    items = tuple(
        ReferencedText(ref, resolve_text(item.content, context.localization).nodes)
        for ref in occurrence.graph.children.get(occurrence.reference, ())
        for item in (occurrence.graph.units[ref].value,)
        if isinstance(item, sem.ListItem)
    )
    line_separator = value.join

    def line_payload(lines: tuple[ReferencedText, ...]) -> TextRealization:
        return TextRealization(
            tuple(
                node
                for index, item in enumerate(lines)
                for node in (
                    *((tree.literal(line_separator),) if index else ()),
                    *item.nodes,
                )
            )
        )

    payload = line_payload(items)
    # Inside a pager each entry is a page unit, and a long entry continues on the next page.
    units: list[ReferencedText] = []
    for item in items:
        length = sum(len(tree.plain(node)) for node in item.nodes)
        if scope.text_capacity is not None and length > scope.text_capacity // 2:
            size = max(1, min(256, scope.text_capacity // 8))
            context.work.consume(1 + length // size)
            units.extend(
                replace(item, nodes=nodes, continuation=index > 0)
                for index, nodes in enumerate(text_fragments(item.nodes, size))
            )
        else:
            units.append(item)
    sequence = TextSequenceRealization(tuple(units), separator=line_separator)
    full = RealizationOffer[RenderTargetT, ContextT, Realization](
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
        preference_priority=value.priority,
    )
    if keep is not None:
        discovered = scope.text_offers(full, payload, keep, value.priority)
        if isinstance(discovered, OfferDiscovery):
            return discovered
        lengths = tuple(sum(len(tree.plain(node)) for node in item.nodes) for item in items)
        total = sum(lengths) + max(0, len(items) - 1) * len(value.join)
        shortened_lines: list[RealizationOffer[RenderTargetT, ContextT, Realization]] = []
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
                offset += length + len(value.join)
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
            *((tree.literal(value.join),) if content else ()),
            *resolve_text(context.chrome.and_n_more(removed), context.localization).nodes,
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


def _primitive_text_offers[RenderTargetT, ContextT](
    scope: DiscordOfferScope[RenderTargetT, ContextT],
    value: primitive.Text | primitive.Heading | primitive.Footer | primitive.Code,
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_controls:
        return ()
    keep = scope.keep
    payload = TextRealization(resolve_text(value.content, context.localization).nodes)
    if isinstance(occurrence.graph.units[occurrence.reference].value, CardSlot):
        slot_plain = "".join(tree.plain(node) for node in payload.nodes)
        payload = replace(
            payload,
            nodes=slice_text(payload.nodes, len(slot_plain) - len(slot_plain.lstrip()), len(slot_plain.rstrip())),
        )
    if isinstance(value, primitive.Heading):
        payload = replace(payload, role="heading", level=value.level)
    elif isinstance(value, primitive.Footer):
        if not any(tree.plain(node).strip() for node in payload.nodes):
            return (
                RealizationOffer[RenderTargetT, ContextT, Realization](
                    occurrence, "empty-note", FlowRealization(), flow=True
                ),
            )
        payload = replace(payload, role="note")
    elif isinstance(value, primitive.Code):
        payload = replace(payload, role="code", language=value.lang)
    full = RealizationOffer[RenderTargetT, ContextT, Realization](
        occurrence,
        "native-text",
        payload,
        fragments=scope.page_breaks(payload) if isinstance(value, primitive.Text | primitive.Code) else None,
        preference_priority=value.priority,
    )
    return scope.text_offers(full, payload, keep, value.priority)


def _gallery_offers[RenderTargetT, ContextT](
    scope: DiscordOfferScope[RenderTargetT, ContextT], value: primitive.Gallery | primitive.MediaCollection
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_v2:
        return ()
    context.work.consume(len(value.items))
    gallery = GalleryRealization(
        tuple(
            scene.GalleryItem(
                item.url or (f"attachment://{item.asset_name}" if item.asset_name is not None else ""),
                resolve_text(item.description, context.localization).plain() if item.description is not None else None,
                item.spoiler,
                item.asset_name,
            )
            for raw in value.items
            for item in (primitive.normalize_gallery_item(raw),)
        ),
        collection=isinstance(value, primitive.MediaCollection),
    )
    refs = occurrence.graph.children.get(occurrence.reference, ())
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence,
            "native-gallery",
            gallery,
            fragments=FragmentContract(
                tuple(frozenset({ref}) for ref in refs), tuple(range(1, len(refs) + 1)), gallery.fragment
            )
            if gallery.collection and refs
            else None,
        ),
    )


def _file_offers[RenderTargetT, ContextT](
    scope: DiscordOfferScope[RenderTargetT, ContextT], value: primitive.File
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    return (
        (
            RealizationOffer[RenderTargetT, ContextT, Realization](
                occurrence,
                "native-file",
                FileRealization(
                    scene.File(
                        asset_key=value.asset_key,
                        name=value.name,
                        media_type=value.media_type,
                        spoiler=value.spoiler,
                    )
                ),
            ),
        )
        if scope.policy.native_v2
        else ()
    )


def _thumbnail_offers[RenderTargetT, ContextT](
    scope: DiscordOfferScope[RenderTargetT, ContextT], value: primitive.Thumbnail
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_v2:
        return ()
    description = resolve_text(value.description, context.localization).plain() if value.description else None
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence, "thumbnail", ThumbnailRealization(scene.Thumbnail(value.url, description, value.spoiler))
        ),
    )


def _separator_offers[RenderTargetT, ContextT](
    scope: DiscordOfferScope[RenderTargetT, ContextT], value: primitive.Sep
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    return (
        (
            RealizationOffer[RenderTargetT, ContextT, Realization](
                occurrence,
                "separator",
                SeparatorRealization(scene.Separator(large=value.large, visible=value.visible)),
            ),
        )
        if scope.policy.native_v2
        else ()
    )


def _primitive_container_offers[RenderTargetT, ContextT](
    scope: DiscordOfferScope[RenderTargetT, ContextT],
    value: primitive.Row[ContextT]
    | primitive.ControlGroup[ContextT]
    | primitive.Section[ContextT]
    | primitive.Panel[ContextT]
    | primitive.Card
    | primitive.Content,
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    if isinstance(value, primitive.Card | primitive.Content) and scope.policy.embed_limits is None:
        return ()
    if not scope.policy.native_controls or (
        isinstance(value, primitive.Section | primitive.Panel) and not scope.policy.native_v2
    ):
        return ()
    children = tuple(
        SemanticOccurrence(
            OccurrenceId((*occurrence.identity.path, ref.keys[-1])),
            occurrence.graph,
            ref,
            occurrence.placement,
            occurrence.origin,
            palette=context.palette,
            enclosing=occurrence.enclosing,
        )
        for ref in occurrence.graph.children.get(occurrence.reference, ())
    )
    return (
        RealizationOffer[RenderTargetT, ContextT, Realization](
            occurrence,
            "native-layout",
            CardRealization(value)
            if isinstance(value, primitive.Card)
            else ClassicContentRealization(
                sum(isinstance(unit.value, primitive.Content) for unit in occurrence.graph.units.values())
            )
            if isinstance(value, primitive.Content)
            else RowRealization()
            if isinstance(value, primitive.Row)
            else ActionsRealization()
            if isinstance(value, primitive.ControlGroup)
            else NativeSectionRealization()
            if isinstance(value, primitive.Section)
            else PanelRealization(value.accent, spoiler=value.spoiler),
            children,
            flow=isinstance(value, primitive.ControlGroup | primitive.Panel),
        ),
    )


def _primitive_control_offers[RenderTargetT, ContextT](
    scope: DiscordOfferScope[RenderTargetT, ContextT],
    value: primitive.Button[ContextT]
    | primitive.RoutedButton
    | primitive.LinkButton
    | primitive.PremiumButton
    | primitive.SelectMenu[ContextT]
    | primitive.RoutedSelect
    | primitive.EntitySelect[ContextT],
) -> Offers[RenderTargetT, ContextT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_controls:
        return ()
    if isinstance(value, primitive.Button | primitive.SelectMenu | primitive.EntitySelect) and len(value.key) > 64:
        value = replace(value, key=control_key(occurrence, consume=context.work.consume))
    candidate = navigation_candidate(value, occurrence, context)
    return (replace(candidate.offer, key="native-control", interaction=True),)


def native_offers[RenderTargetT, ContextT](
    value: NativeValue, scope: DiscordOfferScope[RenderTargetT, ContextT]
) -> Offers[RenderTargetT, ContextT]:
    occurrence, context, policy = scope.occurrence, scope.context, scope.policy
    text_capacity = scope.text_capacity
    if isinstance(value, primitive.Extension):
        adapter = context.extensions.get(value.kind.name)
        if adapter is None or not policy.native_v2:
            ref = occurrence.graph.children[occurrence.reference][0]
            child = SemanticOccurrence(
                OccurrenceId((*occurrence.identity.path, "@fallback")),
                occurrence.graph,
                ref,
                occurrence.placement,
                occurrence.origin,
                palette=context.palette,
                enclosing=occurrence.enclosing,
            )
            return (
                RealizationOffer[RenderTargetT, ContextT, Realization](
                    occurrence, "extension-fallback", FlowRealization(), (child,), flow=True
                ),
            )
        if not isinstance(adapter, ComposableExtension):
            return OfferDiscovery((), DiscoveryCompletion.UNSUPPORTED, "extension adapter needs compose()")
        if any(
            interaction(occurrence.graph.units[ref].value) is not None
            for ref in occurrence.graph.atoms(occurrence.reference)
        ):
            return OfferDiscovery(
                (), DiscoveryCompletion.UNSUPPORTED, "interactive extensions need typed control offers"
            )
        value = replace(adapter.compose(value.payload, context=context), kind=value.kind.name, version=value.version)
    if isinstance(value, primitive.RawItem):
        native = value.composition
        if not policy.native_v2 or native is None:
            return OfferDiscovery((), DiscoveryCompletion.UNSUPPORTED, "RawItem needs a native composition contract")
        if set(native.contract.cost.axes) - {Axis.COMPONENTS, Axis.DISPLAY_TEXT}:
            return OfferDiscovery((), DiscoveryCompletion.UNSUPPORTED, "native V2 additive resource axes")
        resource = SharedUse(
            ResourceIdentity("native", "native:" + "/".join(occurrence.identity.path)), value.factory(), EMPTY_COST
        )
        node = scene.Extension(
            value.kind,
            value.version,
            cast(dict[str, scene.JsonValue], {**value.payload, "resource": resource.identity.key}),
        )
        contract = replace(
            native.contract, shared_costs={**native.contract.shared_costs, resource.identity: EMPTY_COST}
        )
        return (
            RealizationOffer[RenderTargetT, ContextT, Realization](
                occurrence, "native-extension", OpaqueRealization(node, resource, native), atomic=contract
            ),
        )
    if isinstance(value, CardSlot):
        if policy.embed_limits is None:
            return ()
        text_capacity = policy.embed_limits[value.kind]
        value = value.text
    if any(isinstance(ancestor, primitive.Content) for ancestor in occurrence.ancestors()):
        text_capacity = context.capacities.get(DiscordAxis.CONTENT_TEXT, text_capacity)

    scope = replace(scope, text_capacity=text_capacity)
    match value:
        case primitive.Lines():
            return _lines_offers(scope, value)

        case primitive.Text() | primitive.Heading() | primitive.Footer() | primitive.Code():
            return _primitive_text_offers(scope, value)

        case primitive.Gallery() | primitive.MediaCollection():
            return _gallery_offers(scope, value)

        case primitive.File():
            return _file_offers(scope, value)

        case primitive.Thumbnail():
            return _thumbnail_offers(scope, value)

        case primitive.Sep():
            return _separator_offers(scope, value)

        case (
            primitive.Row()
            | primitive.ControlGroup()
            | primitive.Section()
            | primitive.Panel()
            | primitive.Card()
            | primitive.Content()
        ):
            return _primitive_container_offers(scope, value)

        case (
            primitive.Button()
            | primitive.RoutedButton()
            | primitive.LinkButton()
            | primitive.PremiumButton()
            | primitive.SelectMenu()
            | primitive.RoutedSelect()
            | primitive.EntitySelect()
        ):
            return _primitive_control_offers(scope, value)

        case primitive.Time() | primitive.ZonedTime():
            return _timestamp_offers(scope, value)

        case primitive.GalleryItem():
            return ()

        case _:
            raise UnsupportedSemanticError(type(value).__name__)
