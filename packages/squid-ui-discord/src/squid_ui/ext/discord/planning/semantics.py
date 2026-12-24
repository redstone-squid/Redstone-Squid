"""Expose native Discord facts through the portable engine's extension contracts."""

from dataclasses import replace
from typing import Any, cast

from squid_ui.authoring.presentations import Alternatives
from squid_ui.ext.discord.planning.native import index_native, variant_alternatives
from squid_ui.ext.discord.planning.native_offers import native_offers
from squid_ui.ext.discord.planning.navigation import navigation_candidate
from squid_ui.ext.discord.planning.policy import DiscordOfferScope
from squid_ui.ext.discord.primitives import nodes as p
from squid_ui.native import AllocationComparison, NativeTraits, NativeValue
from squid_ui.planning.offers.policy import Offers, OfferScope
from squid_ui.planning.semantic_index import SemanticIndexer


class DiscordSemantics:
    def traits(self, value: NativeValue) -> NativeTraits:
        key = getattr(value, "key", None)
        text = value.content if isinstance(value, p.Text | p.Heading | p.Footer | p.Code) else None
        interaction: dict[str, object] | None = None
        match value:
            case p.Button():
                interaction = {
                    name: getattr(value, name) for name in ("on_click", "disabled", "mode", "guard", "busy", "record")
                }
                if isinstance(value, p.FormButton) and value.form is not None:
                    interaction["form"] = value.form
            case p.RoutedButton():
                interaction = {"route_id": value.route_id, "disabled": value.disabled}
            case p.LinkButton():
                interaction = {"url": value.url, "disabled": value.disabled}
            case p.PremiumButton():
                interaction = {"sku_id": value.sku_id}
            case p.SelectMenu() | p.RoutedSelect():
                interaction = {
                    "options": value.options,
                    "minimum": value.min_values,
                    "maximum": value.max_values,
                    "disabled": value.disabled,
                }
                if isinstance(value, p.SelectMenu):
                    interaction.update(on_select=value.on_select, mode=value.mode, routes=value.routes)
                else:
                    interaction["route_id"] = value.route_id
            case p.EntitySelect():
                interaction = {
                    name: getattr(value, name)
                    for name in ("entity_type", "on_select", "default_values", "conversation_types", "disabled", "mode")
                }
                interaction.update(minimum=value.min_values, maximum=value.max_values)
        boundary = None
        match value:
            case p.Row() | p.Content():
                boundary = ()
            case p.Section():
                boundary = (len(value.texts),)
            case p.Gallery():
                boundary = (len(value.items),)
            case p.Panel():
                boundary = (value.accent, value.spoiler)
            case p.OverflowMenu():
                boundary = tuple(
                    (group.label, tuple(item.description for item in group.items)) for group in value.groups
                )
            case p.Collapsible():
                boundary = ()
            case p.CollapsibleItem():
                boundary = (value.label, value.description, value.expanded)
            case p.Card():
                boundary = (
                    value.url,
                    value.accent,
                    value.image,
                    value.thumbnail,
                    value.timestamp,
                    tuple(entry.inline for entry in value.fields),
                    value.footer.icon_url if value.footer else None,
                    (value.author.url, value.author.icon_url) if value.author else None,
                )
        return NativeTraits(
            key=key,
            text=text,
            interaction=interaction,
            boundary=boundary,
            panel=isinstance(value, p.Panel | p.Card),
            content_axis=isinstance(value, p.Content),
            live=isinstance(value, p.Extension | p.RawItem),
            fallback=value.fallback if isinstance(value, p.Extension) else None,
        )

    def alternatives(self, value: NativeValue) -> Alternatives[Any, Any] | None:
        return variant_alternatives(value) if isinstance(value, p.Variants) else None

    def index(self, value: NativeValue, index: SemanticIndexer[Any, Any], path: tuple[str, ...], parent: Any) -> None:
        index_native(value, index, path, parent)

    def offers[R](self, value: NativeValue, scope: OfferScope[R]) -> Offers[R]:
        return native_offers(value, DiscordOfferScope.from_scope(scope))

    def navigation_candidate(self, value, occurrence, context, *, disabled_controls=True):
        if not disabled_controls and isinstance(value, p.Row):
            value = replace(value, items=tuple(item for item in value.items if not getattr(item, "disabled", False)))
        return navigation_candidate(value, occurrence, context)

    def namespace(self, value: NativeValue, prefix: str) -> NativeValue:
        def item(node: Any) -> Any:
            if isinstance(node, p.OverflowMenu):
                return self.namespace(node, prefix)
            return replace(node, key=f"{prefix}.{node.key}") if isinstance(node, p.Button) else node

        match value:
            case p.Row() | p.ControlGroup():
                return replace(value, items=tuple(item(node) for node in value.items))
            case p.OverflowMenu():
                return replace(
                    value,
                    groups=tuple(
                        replace(
                            group, items=tuple(replace(entry, control=item(entry.control)) for entry in group.items)
                        )
                        for group in value.groups
                    ),
                )
            case p.Section():
                return replace(
                    value,
                    texts=cast(
                        tuple[p.Text | p.Heading | p.Footer, ...],
                        tuple(self.namespace(text, prefix) for text in value.texts),
                    ),
                    accessory=item(value.accessory),
                )
            case p.SelectMenu():
                return replace(value, key=f"{prefix}.{value.key}")
            case _:
                return value

    def same_allocation(self, left: NativeValue, right: NativeValue, comparison: AllocationComparison) -> bool:
        if type(left) is not type(right):
            return False
        match left, right:
            case p.Panel(), p.Panel():
                return replace(left, children=()) == replace(right, children=()) and comparison.same_children(
                    left.children, right.children
                )
            case p.Collapsible(), p.Collapsible():
                return comparison.same_children(left.items, right.items)
            case p.CollapsibleItem(), p.CollapsibleItem():
                return replace(left, children=()) == replace(right, children=()) and comparison.same_children(
                    left.children, right.children
                )
            case p.Section(), p.Section():
                return comparison.same_children(left.texts, right.texts) and comparison.same_node(
                    left.accessory, right.accessory
                )
            case p.RawItem() | p.Extension() | p.Variants(), _:
                return False
            case _:
                return left == right


def install() -> None:
    p.DiscordValue.semantics = DiscordSemantics()
