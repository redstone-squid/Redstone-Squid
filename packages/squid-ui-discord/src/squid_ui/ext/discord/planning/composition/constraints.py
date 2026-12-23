"""Check native component limits during Discord offer discovery."""

from dataclasses import replace

from squid_ui.content.entity import ConversationType
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import ComponentLimits, V2Limits
from squid_ui.ext.discord.planning.composition.projection import discord_sequence, resolve_button, resolve_select
from squid_ui.ext.discord.planning.realizations import (
    CollapsibleItemRealization,
    GalleryRealization,
    ThumbnailRealization,
)
from squid_ui.native import NativeValue
from squid_ui.planning.composition import (
    CandidateViolation,
    CapacityExceeded,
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
    TextSequenceRealization,
)
from squid_ui.target_types import Axis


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

    count = 0 if isinstance(node, scene.EntitySelect) or (paged and component.select_options > 0) else len(node.options)
    errors.extend(
        LocalCapacityExceeded(occurrence, *issue) for issue in component.select_overflows(node.placeholder, count)
    )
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
    for index, option in enumerate(node.options):
        identity = OccurrenceId((*occurrence.path, "@option", str(index)))
        errors.extend(
            LocalCapacityExceeded(identity, *issue)
            for issue in component.option_overflows(option.label, option.value, option.description)
        )
    return tuple(errors)


def button_violations(
    control: scene.Button | scene.RoutedButton | scene.Link, component: ComponentLimits, occurrence: OccurrenceId
) -> tuple[CandidateViolation, ...]:
    url = control.url if isinstance(control, scene.Link) else None
    errors: list[CandidateViolation] = [
        LocalCapacityExceeded(occurrence, *issue) for issue in component.button_overflows(control.label, url)
    ]
    if isinstance(control, scene.Link) and (problem := component.link_problem(url)):
        errors.append(ConstraintViolation(occurrence, problem))
    if isinstance(control, scene.RoutedButton) and len(control.route_id) > component.custom_id:
        errors.append(LocalCapacityExceeded(occurrence, "button.id", len(control.route_id), component.custom_id))
    if component.row_buttons < 1:
        errors.append(LocalCapacityExceeded(occurrence, "row.buttons", 1, component.row_buttons))
    if not control.label and control.emoji is None:
        errors.append(ConstraintViolation(occurrence, "button needs a label"))
    return tuple(errors)


def _routed(node: scene.Node) -> bool:
    match node:
        case scene.RoutedButton() | scene.RoutedSelect():
            return True
        case scene.Row(items=items):
            return any(map(_routed, items))
        case scene.Section(accessory=accessory):
            return _routed(accessory)
        case _:
            return False


def collapsible_violations(
    node: scene.Collapsible, limits: V2Limits, occurrence: OccurrenceId
) -> tuple[CandidateViolation, ...]:
    """Check item counts, item text, and what each item may contain."""
    errors: list[CandidateViolation] = []
    if not node.items:
        errors.append(ConstraintViolation(occurrence, "collapsible needs an item"))
    if len(node.items) > limits.collapsible_items:
        errors.append(LocalCapacityExceeded(occurrence, "collapsible.items", len(node.items), limits.collapsible_items))
    for item in node.items:
        errors.extend(
            LocalCapacityExceeded(occurrence, *issue)
            for issue in limits.collapsible_overflows(item.label, item.description)
        )
        if not item.label:
            errors.append(ConstraintViolation(occurrence, "collapsible item needs a label"))
        if not item.children:
            errors.append(ConstraintViolation(occurrence, "collapsible item needs content"))
        if any(isinstance(child, scene.Panel | scene.Collapsible) for child in item.children):
            errors.append(ConstraintViolation(occurrence, "collapsible item cannot hold a panel or collapsible"))
        if any(map(_routed, item.children)):
            errors.append(
                ConstraintViolation(occurrence, "discord.py cannot dispatch routed controls in a collapsible")
            )
    return tuple(errors)


def validate_control(control: scene.Control, limits: ComponentLimits) -> None:
    """Certify the projected control, including any page-specific menu slice."""
    identity = OccurrenceId(("root",))
    match control:
        case scene.Button() | scene.Link() | scene.RoutedButton():
            errors = button_violations(control, limits, identity)
        case scene.Select() | scene.EntitySelect() | scene.RoutedSelect():
            errors = select_violations(control, limits, identity)
        case _:
            return
    if errors:
        message = f"built Discord control violates its limits: {errors[0]}"
        raise DrawInvariantError(message)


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
                errors = button_violations(resolve_button(payload), component, identity)
            case CollapsibleItemRealization(label=label, description=description) if v2 is not None:
                errors = tuple(
                    LocalCapacityExceeded(identity, *issue) for issue in v2.collapsible_overflows(label, description)
                )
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
            case TextSequenceRealization() if (
                v2 is not None
                and offer.region is not None
                and offer.fragments is not None
                and offer.fragments.legal_ends == (len(payload.items),)
                and offer.fragments.payload == payload.fragment
            ):
                # Splitting an unrelated menu can never rescue an indivisible list
                # that already exceeds the entire message's text budget.
                context.work.consume(len(payload.items))
                used = len(discord_sequence(payload, context.escape_text))
                if used > v2.total_text:
                    errors = (CapacityExceeded(identity, Axis.DISPLAY_TEXT, used, v2.total_text),)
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
