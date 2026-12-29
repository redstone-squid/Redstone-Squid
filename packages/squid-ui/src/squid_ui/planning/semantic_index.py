"""Index authored semantic units and their source identities."""

from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import cached_property
from operator import attrgetter
from types import MappingProxyType
from typing import Any, Literal, Protocol, cast

from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.keys import WRAPPED, kind
from squid_ui.authoring.presentations import (
    Alternatives,
    AtomicNode,
    SemanticRef,
    TextPresentation,
)
from squid_ui.content.text import TextLike
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions.ownership import Controlled
from squid_ui.native import NativeValue
from squid_ui.planning.interaction_handlers import ChoiceCommit, ChooseChoice
from squid_ui.planning.interaction_semantics import (
    DisclosureToggle,
    Interaction,
    ItemBack,
    ItemSummary,
    NavigationChoice,
)
from squid_ui.target_types import Renderable


class Placement(StrEnum):
    CONTENT = "content"
    HEADER = "header"
    FOOTER = "footer"
    NAVIGATION = "navigation"


class UnsupportedSemanticError(LayoutInvariantError):
    """The shared graph has no declared semantics for this vocabulary yet."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(f"semantic correspondence does not yet support {kind}")


@dataclass(frozen=True, slots=True)
class TableCell:
    row: str
    column: str
    content: TextLike


@dataclass(frozen=True, slots=True)
class FieldPart:
    part: Literal["label", "value"]
    content: TextLike


@dataclass(frozen=True, slots=True)
class StructuralGroup:
    part: Literal["columns", "rows", "header", "footer"]


@dataclass(frozen=True, slots=True)
class ItemBranch[RenderTargetT, ContextT]:
    items: sem.Items[RenderTargetT, ContextT]
    item: sem.Item[RenderTargetT, ContextT]


type EmbeddedValue[ContextT] = (
    NativeValue
    | sem.Column
    | sem.TableRow
    | sem.Field
    | sem.ListItem
    | sem.MediaItem
    | sem.ActionRow[ContextT]
    | Interaction[ContextT]
)
type SemanticValue[RenderTargetT, ContextT] = (
    sem.SemanticNode[RenderTargetT, ContextT]
    | sem.Adaptation[RenderTargetT, ContextT]
    | sem.FallbackContent[RenderTargetT, ContextT]
    | EmbeddedValue[ContextT]
    | Alternatives[RenderTargetT, ContextT]
    | AtomicNode[RenderTargetT, ContextT]
    | TableCell
    | FieldPart
    | TextPresentation
    | StructuralGroup
    | ItemBranch[RenderTargetT, ContextT]
)


@dataclass(frozen=True, slots=True)
class SemanticUnit[RenderTargetT, ContextT]:
    reference: SemanticRef
    value: SemanticValue[RenderTargetT, ContextT]
    parent: SemanticRef | None
    atomic: bool
    placement: Placement | None = None

    @property
    def choice_handler(self) -> ChooseChoice[ContextT] | None:
        """Return the generated handler that ties a button to its owning choice group."""
        if isinstance(self.value, sem.Action) and isinstance(self.value.destination, sem.Press):
            handler = self.value.destination.handler
            if isinstance(handler, ChooseChoice):
                return handler
        return None

    @property
    def control_name(self) -> str | None:
        """The short action name, including any owner or generated suffix."""
        value = self.value
        if isinstance(value, sem.Action):
            if choice := self.choice_handler:
                return f"{choice.owner[-1]}.{choice.key}"
            return value.key
        if isinstance(value, DisclosureToggle):
            return f"{value.details.key}.toggle"
        if isinstance(value, NavigationChoice):
            return f"{value.navigation.key}.{value.option.key}"
        if isinstance(value, ItemBack):
            return f"{value.items.key}.back"
        if isinstance(value, sem.Items):
            return f"{value.key}.focus"
        if isinstance(value, sem.Toggle | sem.FormTrigger | sem.Navigation | sem.Choices | sem.EntityPicker):
            return self.reference.keys[-1]
        return None


@dataclass(frozen=True)
class SemanticGraph[RenderTargetT, ContextT]:
    units: Mapping[SemanticRef, SemanticUnit[RenderTargetT, ContextT]]
    children: Mapping[SemanticRef, tuple[SemanticRef, ...]]

    @cached_property
    def _atom_sets(self) -> dict[SemanticRef, frozenset[SemanticRef]]:
        return {}

    @cached_property
    def name_counts(self) -> Mapping[str, int]:
        return MappingProxyType(
            Counter(name for unit in self.units.values() if (name := unit.control_name) is not None)
        )

    @cached_property
    def _atomic_paths(self) -> tuple[SemanticRef, ...]:
        return tuple(sorted((ref for ref, unit in self.units.items() if unit.atomic), key=attrgetter("keys")))

    def resolve(self, reference: SemanticRef) -> SemanticRef:
        if reference in self.units:
            return reference
        matches = [key for key in self.units if key.keys[-len(reference.keys) :] == reference.keys]
        if len(matches) != 1:
            message = f"semantic reference {reference.keys!r} is {'ambiguous' if matches else 'unknown'}"
            raise LayoutInvariantError(message)
        return matches[0]

    def atoms(self, reference: SemanticRef) -> frozenset[SemanticRef]:
        root = self.resolve(reference)
        if (cached := self._atom_sets.get(root)) is not None:
            return cached
        # Native nodes can publish several atoms beneath one semantic path.
        atoms = self._atomic_paths
        start = bisect_left(atoms, root.keys, key=attrgetter("keys"))
        end = start
        while end < len(atoms) and atoms[end].keys[: len(root.keys)] == root.keys:
            end += 1
        result = frozenset(atoms[start:end])
        self._atom_sets[root] = result
        return result

    @property
    def leaves(self) -> frozenset[SemanticRef]:
        return frozenset(key for key, unit in self.units.items() if unit.atomic)


def _key(value: object) -> str | None:
    if isinstance(value, NativeValue):
        return value.semantics.traits(value).key
    match value:
        case (
            sem.Group()
            | sem.Cluster()
            | sem.Stack()
            | sem.Section()
            | sem.Paragraph()
            | sem.Table()
            | sem.List()
            | sem.ListItem()
            | sem.Column()
            | sem.TableRow()
            | sem.Field()
            | sem.Action()
            | sem.Link()
            | sem.ActionRow()
            | sem.Actions()
            | sem.FormTrigger()
            | sem.Choices()
            | sem.EntityPicker()
            | sem.Navigation()
            | sem.Details()
            | sem.Items()
            | sem.Toggle()
            | sem.Paginated()
            | adaptations.Paged()
            | sem.Download()
            | sem.Media()
            | sem.MediaItem()
            | TextPresentation()
            | Alternatives()
            | AtomicNode()
        ):
            return value.key
        case adaptations.Wrapper() if (key := _key(value.node)) is not None:
            # A keyed row that moves stays the same row with or without a wrapper.
            return f"{WRAPPED}{key}"
        case _:
            return None


class GraphVisitor[RenderTargetT, ContextT](Protocol):
    def __call__(
        self,
        value: Renderable[Any, ContextT] | EmbeddedValue[ContextT],
        parent: SemanticRef | None,
        index: int,
        *,
        name: str | None = None,
    ) -> None: ...


class SemanticIndexer[RenderTargetT, ContextT]:
    """Build source identities while a target supplies native structural edges."""

    visit: GraphVisitor[RenderTargetT, ContextT]

    def __init__(
        self, units: dict[SemanticRef, SemanticUnit[RenderTargetT, ContextT]], consume: Callable[[], None] | None
    ) -> None:
        self.units = units
        self.consume = consume

    def add(
        self,
        value: SemanticValue[RenderTargetT, ContextT],
        path: tuple[str, ...],
        parent: SemanticRef | None,
        *,
        atomic: bool,
        placement: Placement | None = None,
    ) -> SemanticRef:
        if self.consume is not None:
            self.consume()
        reference = SemanticRef(path)
        if reference in self.units:
            message = f"duplicate semantic identity {path!r}"
            raise LayoutInvariantError(message)
        self.units[reference] = SemanticUnit(reference, value, parent, atomic, placement)
        return reference


def semantic_graph[RenderTargetT, ContextT](
    node: Renderable[RenderTargetT, ContextT],
    *,
    consume: Callable[[], None] | None = None,
) -> SemanticGraph[RenderTargetT, ContextT]:
    """Index supported structure without lowering it or invoking application callbacks.

    Keys are scoped by their containers. A short reference is accepted only when
    unambiguous. Positional identities do not promise stability under reordering.
    Unsupported nodes are rejected rather than guessed atomic from their shape.
    """
    units: dict[SemanticRef, SemanticUnit[RenderTargetT, ContextT]] = {}

    indexer = SemanticIndexer[RenderTargetT, ContextT](units, consume)
    add = indexer.add
    unkeyed: Counter[tuple[SemanticRef | None, str]] = Counter()

    def visit(
        value: Renderable[Any, ContextT] | EmbeddedValue[ContextT],
        parent: SemanticRef | None,
        index: int,
        *,
        name: str | None = None,
    ) -> None:
        key = name or _key(value)
        if not key:
            # Count elements of one kind, so that text added above a menu does not rename it.
            unkeyed[parent, kind(value)] += 1
            key = f"@{kind(value)}-{unkeyed[parent, kind(value)] - 1}"
        path = (*(() if parent is None else parent.keys), key)
        if isinstance(value, NativeValue):
            alternate = value.semantics.alternatives(value)
            if alternate is not None:
                value = alternate
            else:
                value.semantics.index(value, indexer, path, parent)
                return
        match value:
            case Alternatives():
                root = add(value, path, parent, atomic=False)
                visit(value.content, root, 0)
            case sem.FallbackContent():
                root = add(value, path, parent, atomic=False)
                for i, branch in enumerate((value.primary, *value.alternates)):
                    visit(sem.Group((branch,), key=f"@fallback-{i}"), root, i)
            case adaptations.Wrapper():
                # Every Wrapper and Container subclass is a member of the closed SemanticValue.
                root = add(cast(SemanticValue[RenderTargetT, ContextT], value), path, parent, atomic=False)
                visit(value.node, root, 0)
            case sem.Choices(rows=rows, selection=Controlled() as selection) if rows:
                root = add(value, path, parent, atomic=False)
                previous = set(selection.value)
                commit = ChoiceCommit(selection)
                for i, row in enumerate(rows):
                    # A press may only lead to a selection within the declared bounds.
                    controls = tuple(
                        sem.Action(
                            choice.key,
                            t"{row.label} · {choice.label}" if row.label is not None else choice.label,
                            sem.Press(
                                ChooseChoice(
                                    commit,
                                    choice.key,
                                    value.maximum,
                                    root.keys,
                                    selected=choice.key in previous if value.retained else None,
                                ),
                                selection.policy,
                            ),
                            tone=choice.tone,
                            emoji=choice.emoji,
                            emphasis=sem.Emphasis.STRONG if choice.key in previous else sem.Emphasis.NORMAL,
                            available=value.available
                            and choice.available
                            and (
                                len(previous) > value.minimum
                                if choice.key in previous
                                else value.maximum == 1 or len(previous) < value.maximum
                            ),
                        )
                        for choice in row.choices
                    )
                    visit(sem.ActionRow(None, controls), root, i)
            case sem.Table():
                root = add(value, path, parent, atomic=False)
                columns = add(StructuralGroup("columns"), (*path, "columns"), root, atomic=False)
                for i, column in enumerate(value.columns.columns):
                    visit(column, columns, i)
                rows = add(StructuralGroup("rows"), (*path, "rows"), root, atomic=False)
                for i, row in enumerate(value.rows):
                    row_key = row.key or f"@{i}"
                    row_ref = add(row, (*rows.keys, row_key), rows, atomic=False)
                    for j, (column, cell) in enumerate(zip(value.columns.columns, row.cells, strict=True)):
                        column_key = column.key or f"@{j}"
                        add(TableCell(row_key, column_key, cell), (*row_ref.keys, column_key), row_ref, atomic=True)
            case sem.Media():
                root = add(value, path, parent, atomic=False)
                for i, item in enumerate(value.items):
                    visit(item, root, i)
            case sem.Figure():
                root = add(value, path, parent, atomic=False)
                visit(value.media, root, 0)
                if value.caption is not None:
                    add(sem.Paragraph(value.caption), (*path, "@caption"), root, atomic=True)
            case sem.Fields():
                root = add(value, path, parent, atomic=False)
                for i, entry in enumerate(value.fields):
                    visit(entry, root, i)
            case sem.Field():
                root = add(value, path, parent, atomic=False)
                add(FieldPart("label", value.label), (*path, "label"), root, atomic=True)
                add(FieldPart("value", value.value), (*path, "value"), root, atomic=True)
            case sem.List():
                root = add(value, path, parent, atomic=False)
                for i, item in enumerate(value.items):
                    visit(item, root, i)
            case sem.Navigation():
                root = add(value, path, parent, atomic=False)
                for option in value.options:
                    add(NavigationChoice(value, option), (*path, option.key), root, atomic=True)
            case sem.Details():
                root = add(value, path, parent, atomic=False)
                add(DisclosureToggle(value), (*path, "@toggle"), root, atomic=True)
                for i, child in enumerate(value.children):
                    visit(child, root, i)
            case sem.Items():
                root = add(value, path, parent, atomic=False)
                for item in value.items:
                    branch = add(ItemBranch(value, item), (*path, item.key), root, atomic=False)
                    add(ItemSummary(value, item), (*branch.keys, "@summary"), branch, atomic=True)
                    for i, child in enumerate(item.children):
                        visit(child, branch, i)
                add(ItemBack(value), (*path, "@back"), root, atomic=True)
            case sem.Actions():
                root = add(value, path, parent, atomic=False)
                for i, control in enumerate(value.items):
                    visit(control, root, i)
            case sem.ActionRow():
                root = add(value, path, parent, atomic=False)
                for i, control in enumerate(value.controls):
                    visit(control, root, i)
            case sem.Container():
                root = add(cast(SemanticValue[RenderTargetT, ContextT], value), path, parent, atomic=False)
                if isinstance(value, sem.Section | sem.Article) and value.heading is not None:
                    add(value.heading, (*path, "@heading"), root, atomic=True, placement=Placement.HEADER)
                if isinstance(value, sem.Paginated):
                    header = add(
                        StructuralGroup("header"), (*path, "@header"), root, atomic=False, placement=Placement.HEADER
                    )
                    for i, child in enumerate(value.header):
                        visit(child, header, i)
                for i, child in enumerate(value.children):
                    visit(child, root, i)
                if isinstance(value, sem.Paginated) or (isinstance(value, sem.Section) and value.footer):
                    footer = add(
                        StructuralGroup("footer"), (*path, "@footer"), root, atomic=False, placement=Placement.FOOTER
                    )
                    for i, child in enumerate(value.footer):
                        visit(child, footer, i)
            case _ if sem.is_semantic_leaf(value):
                add(value, path, parent, atomic=True)
            case (
                sem.MediaItem()
                | TextPresentation()
                | AtomicNode()
                | sem.Column()
                | sem.ListItem()
                | sem.Action()
                | sem.Link()
            ):
                add(value, path, parent, atomic=True)
            case _:
                raise UnsupportedSemanticError(type(value).__name__)

    indexer.visit = visit
    visit(node, None, 0)
    children: dict[SemanticRef, list[SemanticRef]] = {}
    for reference, unit in units.items():
        if consume is not None:
            consume()
        if unit.parent is not None:
            children.setdefault(unit.parent, []).append(reference)
    return SemanticGraph(
        MappingProxyType(units), MappingProxyType({ref: tuple(values) for ref, values in children.items()})
    )
