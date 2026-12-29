"""Discord native structure, preservation rules, and shared planner integration."""

from dataclasses import dataclass
from typing import Any, Literal, cast

from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import Alternative, Alternatives, Fidelity, SemanticRef
from squid_ui.ext.discord.primitives import nodes as primitive
from squid_ui.native import NativeValue
from squid_ui.paths import Path, Position
from squid_ui.planning.semantic_index import SemanticIndexer, UnsupportedSemanticError
from squid_ui.target_types import Renderable


@dataclass(frozen=True, slots=True)
class CardSlot(primitive.DiscordValue):
    kind: Literal["title", "field_name", "field_value", "footer", "author"]
    text: primitive.Text


def variant_alternatives(value: primitive.Variants[Any]) -> Alternatives[Any, Any]:
    """Expose native ladders through checked coverage and interaction declarations."""
    choices: list[Alternative[Any, Any]] = []
    for index, variant in enumerate(value.variants):
        if variant.fidelity is primitive.Fidelity.LOSSY and variant.contract is None:
            message = "lossy native Variants require an explicit Variant.contract"
            raise UnsupportedSemanticError(message)
        choices.append(
            Alternative(
                sem.Group[Any, Any](variant.nodes, key=primitive.VARIANT),
                key=f"rung-{index}",
                fidelity=variant.contract or Fidelity(),
                preference=index
                + len(value.variants)
                * (
                    2
                    if variant.contract is not None and not variant.contract.lossless
                    else 1
                    if variant.fidelity is primitive.Fidelity.REFORMATTED
                    else 0
                ),
                correspondence=variant.correspondence,
                requires=variant.requires,
            )
        )
    return Alternatives(
        value.content or sem.Group[Any, Any](value.variants[0].nodes, key=primitive.VARIANT),
        tuple(choices),
        key=Position("variants") if value.key is None else value.key,
        priority=value.priority,
    )


def index_native(value: NativeValue, index: SemanticIndexer[Any, Any], path: Path, parent: SemanticRef | None) -> None:
    add, visit = index.add, index.visit
    match value:
        case primitive.Extension():
            root = add(value, path, parent, atomic=False)
            visit(cast(Renderable[Any, Any], value.fallback), root, 0, name=Position("fallback"))

        case primitive.Row() | primitive.ControlGroup():
            root = add(value, path, parent, atomic=False)
            for i, control in enumerate(value.items):
                visit(control, root, i)

        case primitive.Content():
            root = add(value, path, parent, atomic=False)
            add(
                primitive.Text(value.content, priority=value.priority),
                (*path, Position("text")),
                root,
                atomic=True,
            )

        case primitive.Card():
            root = add(value, path, parent, atomic=False)
            description = add(
                sem.Group[Any, Any](()),
                (*path, Position("description")),
                root,
                atomic=False,
            )
            for i, child in enumerate(value.children):
                visit(child, description, i)
            if value.title is not None:
                add(CardSlot("title", primitive.card_text(value.title)), (*path, Position("title")), root, atomic=True)
            if value.footer is not None:
                add(
                    CardSlot("footer", primitive.card_text(value.footer.text)),
                    (*path, Position("footer")),
                    root,
                    atomic=True,
                )
            if value.author is not None:
                add(
                    CardSlot("author", primitive.card_text(value.author.name)),
                    (*path, Position("author")),
                    root,
                    atomic=True,
                )
            for i, entry in enumerate(value.fields):
                add(
                    CardSlot("field_name", primitive.card_text(entry.name)),
                    (*path, Position("field-name", i)),
                    root,
                    atomic=True,
                )
                add(
                    CardSlot("field_value", primitive.card_text(entry.value)),
                    (*path, Position("field-value", i)),
                    root,
                    atomic=True,
                )

        case primitive.Gallery() | primitive.MediaCollection():
            root = add(value, path, parent, atomic=False)
            for i, item in enumerate(value.items):
                visit(item, root, i)

        case primitive.Lines():
            root = add(value, path, parent, atomic=False)
            for i, line in enumerate(value.lines):
                visit(sem.ListItem(value.keys[i] if value.keys else None, line), root, i)

        case primitive.Section():
            root = add(value, path, parent, atomic=False)
            for i, child in enumerate(value.texts):
                visit(child, root, i)
            visit(value.accessory, root, len(value.texts))

        case primitive.OverflowMenu():
            root = add(value, path, parent, atomic=False)
            for i, item in enumerate(value.items):
                visit(item.control, root, i)

        case primitive.Panel():
            root = add(value, path, parent, atomic=False)
            for i, child in enumerate(value.children):
                visit(child, root, i)

        case primitive.Collapsible():
            root = add(value, path, parent, atomic=False)
            for i, item in enumerate(value.items):
                visit(item, root, i)

        case primitive.CollapsibleItem():
            root = add(value, path, parent, atomic=False)
            for i, child in enumerate(value.children):
                visit(child, root, i)

        case (
            primitive.GalleryItem()
            | primitive.File()
            | primitive.RawItem()
            | primitive.Button()
            | primitive.RoutedButton()
            | primitive.LinkButton()
            | primitive.PremiumButton()
            | primitive.SelectMenu()
            | primitive.RoutedSelect()
            | primitive.EntitySelect()
            | primitive.Text()
            | primitive.Heading()
            | primitive.Footer()
            | primitive.Code()
            | primitive.Thumbnail()
            | primitive.Sep()
            | primitive.Time()
            | primitive.ZonedTime()
        ):
            add(value, path, parent, atomic=True)

        case _:
            raise UnsupportedSemanticError(type(value).__name__)
