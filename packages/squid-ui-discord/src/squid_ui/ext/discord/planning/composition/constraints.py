"""Check native component limits during Discord offer discovery."""

from dataclasses import replace

from squid_ui.content.entity import ConversationType
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import ComponentLimits, V2Limits
from squid_ui.ext.discord.planning.composition.projection import resolve_select
from squid_ui.ext.discord.planning.realizations import GalleryRealization, ThumbnailRealization
from squid_ui.native import NativeValue
from squid_ui.planning import controls
from squid_ui.planning.composition import (
    CandidateViolation,
    ConstraintViolation,
    LocalCapacityExceeded,
    OccurrenceId,
    OfferDiscovery,
    PlanningContext,
)
from squid_ui.planning.offers.policy import Offers
from squid_ui.planning.realizations import (
    ControlRealization,
    EntityRealization,
    ImageRealization,
    SelectRealization,
)


def select_violations(
    node: scene.Select | scene.RoutedSelect | scene.EntitySelect,
    component: ComponentLimits,
    occurrence: OccurrenceId,
    *,
    paged: bool = False,
) -> tuple[CandidateViolation, ...]:
    """Discord's native limits for one menu; core offers already reject malformed menus."""
    errors: list[CandidateViolation] = []

    def check(identity: OccurrenceId, name: str, used: int, capacity: int) -> None:
        if used > capacity:
            errors.append(LocalCapacityExceeded(identity, name, used, capacity))

    check(occurrence, "select.placeholder", len(node.placeholder or ""), component.select_placeholder)
    # Mounted controls encode their local binding key when wired to a message.
    if isinstance(node, scene.RoutedSelect):
        check(occurrence, "select.id", len(node.route_id), component.custom_id)
    if isinstance(node, scene.EntitySelect):
        check(occurrence, "select.max_values", node.max_values, component.select_options)
        if any(
            value
            in (
                ConversationType.WORKSPACE_PUBLIC,
                ConversationType.WORKSPACE_PRIVATE,
                ConversationType.DIRECT,
                ConversationType.GROUP_DIRECT,
            )
            for value in node.conversation_types
        ):
            errors.append(ConstraintViolation(occurrence, "Discord conversation family"))
        return tuple(errors)
    if not paged or component.select_options == 0:
        check(occurrence, "select.options", len(node.options), component.select_options)
    for index, option in enumerate(node.options):
        identity = OccurrenceId((*occurrence.path, "@option", str(index)))
        check(identity, "select.option.label", len(option.label), component.option_label)
        check(identity, "select.option.value", len(option.value), component.option_value)
        check(identity, "select.option.description", len(option.description or ""), component.option_description)
    return tuple(errors)


def button_violations(
    control: ControlRealization, component: ComponentLimits, occurrence: OccurrenceId
) -> tuple[CandidateViolation, ...]:
    url = control.destination.url if isinstance(control.destination, controls.Url) else ""
    route = control.destination.route_id if isinstance(control.destination, controls.Route) else ""
    errors: list[CandidateViolation] = [
        LocalCapacityExceeded(occurrence, name, used, capacity)
        for name, used, capacity in (
            ("button.label", len(control.label), component.button_label),
            ("button.url", len(url), component.link_url),
            ("button.id", len(route), component.custom_id),
            ("row.buttons", 1, component.row_buttons),
        )
        if used > capacity
    ]
    if not control.label and control.emoji is None:
        errors.append(ConstraintViolation(occurrence, "button needs a label"))
    return tuple(errors)


def constrain_offers[R](
    offers: Offers[R], context: PlanningContext, component: ComponentLimits, *, v2: V2Limits | None = None
) -> Offers[R]:
    """Attach failures that cannot be repaired by placing the offer on a different page."""
    domain = offers.offers if isinstance(offers, OfferDiscovery) else offers
    checked = []
    for offer in domain:
        payload = offer.payload
        identity = offer.occurrence.identity
        errors: tuple[CandidateViolation, ...] = ()
        match payload:
            case ControlRealization() if offer.fragments is None:
                errors = button_violations(payload, component, identity)
            case EntityRealization(node=node) if offer.fragments is None:
                errors = select_violations(resolve_select(node), component, identity)
            case SelectRealization(node=node):
                # Shared select offers preserve each option across all cuts.
                # A native extension can supply its own fragment constructor.
                occurrence = offer.occurrence
                custom = isinstance(occurrence.graph.units[occurrence.reference].value, NativeValue)
                paged = offer.region is not None and offer.region.max_units is not None
                if offer.fragments is None or (paged and not custom) or component.select_options == 0:
                    context.work.consume(len(node.options))
                    errors = select_violations(resolve_select(node), component, identity, paged=paged)
            case ImageRealization() | ThumbnailRealization() | GalleryRealization() if v2 is not None and (
                offer.fragments is None
                or (isinstance(payload, GalleryRealization) and offer.fragments.payload == payload.fragment)
            ):
                if isinstance(payload, GalleryRealization):
                    descriptions = tuple(item.description for item in payload.items)
                elif isinstance(payload, ThumbnailRealization):
                    descriptions = (payload.node.description,)
                else:
                    descriptions = (payload.description,)
                context.work.consume(len(descriptions))
                errors = tuple(
                    LocalCapacityExceeded(identity, "media.description", len(description), v2.gallery_item_description)
                    for description in descriptions
                    if description is not None and len(description) > v2.gallery_item_description
                )
        checked.append(replace(offer, rejections=(*offer.rejections, *errors)) if errors else offer)
    return replace(offers, offers=tuple(checked)) if isinstance(offers, OfferDiscovery) else tuple(checked)
