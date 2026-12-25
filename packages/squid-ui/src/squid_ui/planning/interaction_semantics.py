"""Compare interaction behavior without inspecting dataclass fields or invoking handlers."""

from dataclasses import dataclass
from typing import Any, assert_never

from squid_ui.authoring import semantic as sem
from squid_ui.native import NativeTraits, NativeValue


@dataclass(frozen=True, slots=True)
class NavigationChoice[ContextT]:
    """One destination retains the navigation owner when displayed independently."""

    navigation: sem.Navigation[ContextT]
    option: sem.NavOption


@dataclass(frozen=True, slots=True)
class DisclosureToggle[ContextT]:
    """The disclosure action is distinct from the content it reveals."""

    details: sem.Details[Any, ContextT]


@dataclass(frozen=True, slots=True)
class ItemSummary[ContextT]:
    items: sem.Items[Any, ContextT]
    item: sem.Item[Any, ContextT]


@dataclass(frozen=True, slots=True)
class ItemBack[ContextT]:
    items: sem.Items[Any, ContextT]


type Interaction[ContextT] = (
    NativeValue
    | sem.Action[ContextT]
    | sem.RoutedAction
    | sem.Link
    | sem.Choices[ContextT]
    | sem.EntityPicker[ContextT]
    | sem.RoutedChoices
    | sem.FormTrigger[ContextT]
    | sem.Toggle[ContextT]
    | NavigationChoice[ContextT]
    | DisclosureToggle[ContextT]
    | ItemSummary[ContextT]
    | ItemBack[ContextT]
)


def interaction_changes[ContextT](
    source: Interaction[ContextT] | None, target: Interaction[ContextT] | None
) -> frozenset[str]:
    """Return changed behavior attributes; labels and visual styling are presentation.

    Comparing against None describes all the behavior a control introduces or removes.
    Ownership values include their application callbacks, but comparing them never
    invokes those callbacks. New interaction types must explicitly join this contract.
    """
    if source is None:
        return frozenset() if target is None else interaction_changes(target, None)
    if isinstance(source, NativeValue):
        before = NativeTraits.of(source).interaction or {}
        after = NativeTraits.of(target).interaction
        changed = frozenset(
            name for name, value in before.items() if after is None or name not in after or value != after[name]
        )
        return changed | {"kind"} if type(source) is not type(target) else changed
    match source:
        case ItemSummary():
            other = target if isinstance(target, ItemSummary) else None
            changes = (
                ("opened", other is None or source.items.opened != other.items.opened),
                ("item", other is None or source.item.key != other.item.key),
            )
        case ItemBack():
            other = target if isinstance(target, ItemBack) else None
            changes = (("opened", other is None or source.items.opened != other.items.opened),)
        case DisclosureToggle():
            other = target if isinstance(target, DisclosureToggle) else None
            changes = (("open", other is None or source.details.open != other.details.open),)
        case NavigationChoice():
            other = target if isinstance(target, NavigationChoice) else None
            changes = (
                ("current", other is None or source.navigation.current != other.navigation.current),
                ("destination", other is None or source.option.key != other.option.key),
                ("available", other is None or source.option.available != other.option.available),
            )
        case sem.Action(destination=sem.Press() as press):
            other = target if isinstance(target, sem.Action) else None
            after = other.destination if other is not None and isinstance(other.destination, sem.Press) else None
            changes = (
                ("on_trigger", after is None or press.handler != after.handler),
                ("available", other is None or source.available != other.available),
                ("mode", after is None or press.policy.mode != after.policy.mode),
                ("guard", after is None or press.policy.guard != after.policy.guard),
                ("busy", after is None or press.policy.busy != after.policy.busy),
                ("record", after is None or press.record != after.record),
            )
        case sem.Action(destination=route):
            other = target if isinstance(target, sem.Action) else None
            changes = (
                ("route_id", other is None or route != other.destination),
                ("available", other is None or source.available != other.available),
            )
        case sem.RoutedAction():
            other = target if isinstance(target, sem.RoutedAction) else None
            changes = (
                ("route_id", other is None or source.route_id != other.route_id),
                ("available", other is None or source.available != other.available),
            )
        case sem.Link():
            other = target if isinstance(target, sem.Link) else None
            changes = (("url", other is None or source.url != other.url),)
        case sem.Choices():
            other = target if isinstance(target, sem.Choices) else None
            changes = (
                ("choices", other is None or source.choices != other.choices),
                ("rows", other is None or source.rows != other.rows),
                ("available", other is None or source.available != other.available),
                (
                    "selection",
                    other is None or source.selection != other.selection or source.retained != other.retained,
                ),
                ("minimum", other is None or source.minimum != other.minimum),
                ("maximum", other is None or source.maximum != other.maximum),
            )
        case sem.EntityPicker():
            other = target if isinstance(target, sem.EntityPicker) else None
            changes = (
                ("entity_type", other is None or source.entity_type != other.entity_type),
                ("choices", other is None or source.choices != other.choices),
                ("selection", other is None or source.selection != other.selection),
                ("minimum", other is None or source.minimum != other.minimum),
                ("maximum", other is None or source.maximum != other.maximum),
                ("conversation_types", other is None or source.conversation_types != other.conversation_types),
            )
        case sem.RoutedChoices():
            other = target if isinstance(target, sem.RoutedChoices) else None
            changes = (
                ("choices", other is None or source.choices != other.choices),
                ("route_id", other is None or source.route_id != other.route_id),
                ("minimum", other is None or source.minimum != other.minimum),
                ("maximum", other is None or source.maximum != other.maximum),
                ("available", other is None or source.available != other.available),
                ("selected", other is None or source.selected != other.selected),
            )
        case sem.FormTrigger():
            other = target if isinstance(target, sem.FormTrigger) else None
            changes = (
                ("spec", other is None or source.spec != other.spec),
                ("available", other is None or source.available != other.available),
                ("on_submit", other is None or source.on_submit != other.on_submit),
                ("mode", other is None or source.mode != other.mode),
                ("guard", other is None or source.guard != other.guard),
                ("record", other is None or source.record != other.record),
            )
        case sem.Toggle():
            other = target if isinstance(target, sem.Toggle) else None
            changes = (
                ("on", other is None or source.on != other.on),
                ("available", other is None or source.available != other.available),
            )
        case _:
            assert_never(source)
    changed = frozenset(name for name, differs in changes if differs)
    return changed | {"kind"} if type(source) is not type(target) else changed
