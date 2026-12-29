"""Offer realizations for explicitly authored primitive nodes."""

from dataclasses import replace
from typing import Any, cast

from squid_i18n import tree
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import SemanticRef
from squid_ui.content.assets import Asset
from squid_ui.content.text import Text, TextLike
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import DiscordAxis
from squid_ui.ext.discord.planning.native import CardSlot
from squid_ui.ext.discord.planning.native_extensions import ComposableExtension
from squid_ui.ext.discord.planning.policy import DiscordOfferScope
from squid_ui.ext.discord.planning.realizations import (
    CardRealization,
    ClassicContentRealization,
    CollapsibleItemRealization,
    CollapsibleRealization,
    FileRealization,
    GalleryRealization,
    NativeSectionRealization,
    OpaqueRealization,
    OverflowRealization,
    SeparatorRealization,
    ThumbnailRealization,
)
from squid_ui.ext.discord.primitives import nodes as primitive
from squid_ui.native import NativeValue
from squid_ui.paths import Position, path_text
from squid_ui.planning.composition import (
    DiscoveryCompletion,
    FragmentContract,
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
    RealizationOffer,
    ResourceIdentity,
    SemanticOccurrence,
    SharedUse,
)
from squid_ui.planning.offers.content import line_offers, timestamp_offers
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
)
from squid_ui.planning.resources import EMPTY_COST
from squid_ui.planning.semantic_correspondence import interaction
from squid_ui.planning.semantic_index import UnsupportedSemanticError
from squid_ui.planning.text_presentations import (
    slice_text,
)
from squid_ui.target_types import Axis


def _lines_offers[RenderTargetT](
    scope: DiscordOfferScope[RenderTargetT], value: primitive.Lines
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_controls:
        return ()
    items = tuple(
        ReferencedText(ref, item.content.document(context.localization).nodes)
        for ref in occurrence.graph.children.get(occurrence.reference, ())
        for item in (occurrence.graph.units[ref].value,)
        if isinstance(item, sem.ListItem)
    )
    return line_offers(scope, items, value.join, value.priority)


def _primitive_text_offers[RenderTargetT](
    scope: DiscordOfferScope[RenderTargetT],
    value: primitive.Text | primitive.Heading | primitive.Footer | primitive.Code,
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_controls:
        return ()
    keep = scope.keep
    payload = TextRealization(Text(value.content).document(context.localization).nodes)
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
                RealizationOffer[RenderTargetT, Realization](occurrence, "empty-note", FlowRealization(), flow=True),
            )
        payload = replace(payload, role="note")
    elif isinstance(value, primitive.Code):
        payload = replace(payload, role="code", language=value.lang, colored=tree.has_color(payload.nodes))
    full = RealizationOffer[RenderTargetT, Realization](
        occurrence,
        "native-text",
        payload,
        preference_priority=value.priority,
    )
    return scope.text_offers(full, payload, keep, value.priority)


def gallery_offers[RenderTargetT](
    occurrence: SemanticOccurrence[RenderTargetT],
    context: PlanningContext,
    value: primitive.Gallery | primitive.MediaCollection | sem.Media,
) -> Offers[RenderTargetT]:
    context.work.consume(len(value.items))
    assets: list[Asset | None] = []
    items: list[scene.GalleryItem] = []
    for item in value.items:
        if isinstance(item, sem.MediaItem):
            source = item.source
            name = None
            url = source if isinstance(source, str) else source.url
            asset = source if isinstance(source, Asset) and url is None else None
            if asset is not None:
                name = asset.name
                url = f"attachment://{name}"
            assets.append(asset)
            assert url is not None
        else:
            name = item.asset_name
            url = item.url or (f"attachment://{name}" if name is not None else "")
        description = (
            Text(item.description).document(context.localization).plain() if item.description is not None else None
        )
        items.append(scene.GalleryItem(url, description, item.spoiler, name))
    gallery = GalleryRealization(
        tuple(items),
        collection=isinstance(value, primitive.MediaCollection | sem.Media),
        assets=tuple(assets),
    )
    refs = occurrence.graph.children.get(occurrence.reference, ())
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "gallery" if isinstance(value, sem.Media) else "native-gallery",
            gallery,
            fragments=FragmentContract(
                tuple(frozenset({ref}) for ref in refs), tuple(range(1, len(refs) + 1)), gallery.fragment
            )
            if gallery.collection and refs
            else None,
        ),
    )


def _file_offers[RenderTargetT](
    scope: DiscordOfferScope[RenderTargetT], value: primitive.File
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    return (
        (
            RealizationOffer[RenderTargetT, Realization](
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


def _thumbnail_offers[RenderTargetT](
    scope: DiscordOfferScope[RenderTargetT], value: primitive.Thumbnail
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_v2:
        return ()
    description = Text(value.description).document(context.localization).plain() if value.description else None
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "thumbnail",
            ThumbnailRealization(scene.Thumbnail(value.url, description, value.spoiler, value.size)),
        ),
    )


def _separator_offers[RenderTargetT](
    scope: DiscordOfferScope[RenderTargetT], value: primitive.Sep
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    return (
        (
            RealizationOffer[RenderTargetT, Realization](
                occurrence,
                "separator",
                SeparatorRealization(scene.Separator(large=value.large, visible=value.visible)),
            ),
        )
        if scope.policy.native_v2
        else ()
    )


def _primitive_container_offers[RenderTargetT](
    scope: DiscordOfferScope[RenderTargetT],
    value: primitive.Row[Any]
    | primitive.ControlGroup[Any]
    | primitive.Section[Any]
    | primitive.Panel[Any]
    | primitive.Collapsible[Any]
    | primitive.CollapsibleItem[Any]
    | primitive.OverflowMenu[Any]
    | primitive.Card
    | primitive.Content,
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    if isinstance(value, primitive.Card | primitive.Content) and scope.policy.embed_limits is None:
        return ()
    if not scope.policy.native_controls or (
        isinstance(
            value,
            primitive.Section
            | primitive.Panel
            | primitive.Collapsible
            | primitive.CollapsibleItem
            | primitive.OverflowMenu,
        )
        and not scope.policy.native_v2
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
    payload: Realization
    if isinstance(value, primitive.Card):
        title = footer = author = description = None
        names: list[SemanticRef] = []
        values: list[SemanticRef] = []
        for child in children:
            ref = child.reference
            slot = occurrence.graph.units[ref].value
            match slot:
                case sem.Group():
                    description = ref
                case CardSlot(kind="title"):
                    title = ref
                case CardSlot(kind="footer"):
                    footer = ref
                case CardSlot(kind="author"):
                    author = ref
                case CardSlot(kind="field_name"):
                    names.append(ref)
                case CardSlot(kind="field_value"):
                    values.append(ref)
        assert description is not None
        payload = CardRealization(value, description, title, footer, author, tuple(zip(names, values, strict=True)))
    elif isinstance(value, primitive.Content):
        payload = ClassicContentRealization(
            sum(isinstance(unit.value, primitive.Content) for unit in occurrence.graph.units.values())
        )
    elif isinstance(value, primitive.Row):
        payload = RowRealization()
    elif isinstance(value, primitive.ControlGroup):
        payload = ActionsRealization()
    elif isinstance(value, primitive.Section):
        payload = NativeSectionRealization()
    elif isinstance(value, primitive.OverflowMenu):

        def plain(text: TextLike | None) -> str | None:
            return None if text is None else Text(text).document(context.localization).plain()

        payload = OverflowRealization(
            tuple(
                (plain(group.label), tuple(plain(item.description) for item in group.items)) for group in value.groups
            )
        )
    elif isinstance(value, primitive.Collapsible):
        payload = CollapsibleRealization()
    elif isinstance(value, primitive.CollapsibleItem):
        payload = CollapsibleItemRealization(
            Text(value.label).document(context.localization).plain(),
            Text(value.description).document(context.localization).plain() if value.description is not None else None,
            value.expanded,
        )
    else:
        payload = PanelRealization(value.accent, spoiler=value.spoiler)
    return (
        RealizationOffer[RenderTargetT, Realization](
            occurrence,
            "native-layout",
            payload,
            children,
            flow=isinstance(
                value,
                primitive.ControlGroup | primitive.Panel | primitive.Collapsible | primitive.CollapsibleItem,
            ),
        ),
    )


def _primitive_control_offers[RenderTargetT](
    scope: DiscordOfferScope[RenderTargetT],
    value: primitive.Button[Any]
    | primitive.RoutedButton
    | primitive.LinkButton
    | primitive.PremiumButton
    | primitive.SelectMenu[Any]
    | primitive.RoutedSelect
    | primitive.EntitySelect[Any],
) -> Offers[RenderTargetT]:
    occurrence = scope.occurrence
    context = scope.context
    if not scope.policy.native_controls:
        return ()
    if isinstance(value, primitive.Button | primitive.SelectMenu | primitive.EntitySelect):
        value = replace(value, key=control_key(occurrence, consume=context.work.consume))
    candidate = navigation_candidate(value, occurrence, context)
    return (replace(candidate.offer, key="native-control", interaction=True),)


def native_offers[RenderTargetT](value: NativeValue, scope: DiscordOfferScope[RenderTargetT]) -> Offers[RenderTargetT]:
    occurrence, context, policy = scope.occurrence, scope.context, scope.policy
    if isinstance(value, primitive.Extension):
        adapter = context.extensions.get(value.kind.name)
        if adapter is None or not policy.native_v2:
            ref = occurrence.graph.children[occurrence.reference][0]
            child = SemanticOccurrence(
                OccurrenceId((*occurrence.identity.path, Position("fallback"))),
                occurrence.graph,
                ref,
                occurrence.placement,
                occurrence.origin,
                palette=context.palette,
                enclosing=occurrence.enclosing,
            )
            return (
                RealizationOffer[RenderTargetT, Realization](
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
            ResourceIdentity("native", f"native:{path_text(occurrence.identity.path)}"), value.factory(), EMPTY_COST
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
            RealizationOffer[RenderTargetT, Realization](
                occurrence, "native-extension", OpaqueRealization(node, resource, native), atomic=contract
            ),
        )
    text_capacity = None
    if isinstance(value, CardSlot):
        if policy.embed_limits is None:
            return ()
        text_capacity = policy.embed_limits[value.kind]
        value = value.text
    if (
        (content_limit := context.capacities.get(DiscordAxis.CONTENT_TEXT)) is not None
        and isinstance(value, primitive.Text | primitive.Code | primitive.Lines | primitive.Heading | primitive.Footer)
        and any(isinstance(ancestor, primitive.Content) for ancestor in occurrence.ancestors())
    ):
        text_capacity = content_limit

    if text_capacity is not None:
        scope = replace(scope, native_text_capacity=text_capacity)
    match value:
        case primitive.Lines():
            return _lines_offers(scope, value)

        case primitive.Text() | primitive.Heading() | primitive.Footer() | primitive.Code():
            return _primitive_text_offers(scope, value)

        case primitive.Gallery() | primitive.MediaCollection():
            return gallery_offers(occurrence, context, value) if scope.policy.native_v2 else ()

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
            | primitive.Collapsible()
            | primitive.CollapsibleItem()
            | primitive.OverflowMenu()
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
            if not scope.policy.native_controls:
                return ()
            timestamp = (
                sem.Timestamp(value.instant, sem.TimeStyle(value.style))
                if isinstance(value, primitive.Time)
                else sem.ZonedTimestamp(value.value)
            )
            return timestamp_offers(scope, timestamp, native_prefix=value.prefix)

        case primitive.GalleryItem():
            return ()

        case _:
            raise UnsupportedSemanticError(type(value).__name__)
