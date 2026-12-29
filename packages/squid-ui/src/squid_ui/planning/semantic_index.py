"""Index authored semantic units and their source identities."""

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from functools import cached_property
from types import MappingProxyType
from typing import Any, Literal, Protocol, cast

from squid_i18n.text import source_text
from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import (
    Alternatives,
    AtomicNode,
    SemanticRef,
    TextPresentation,
)
from squid_ui.content.text import TextLike
from squid_ui.errors import LayoutError, LayoutInvariantError
from squid_ui.interactions.ownership import Controlled
from squid_ui.native import NativeTraits, NativeValue
from squid_ui.paths import ElementName, Key, Path, Position, Step, Wrapped, authored
from squid_ui.planning.interaction_handlers import ChoiceCommit, ChooseChoice
from squid_ui.planning.interaction_semantics import (
    DisclosureToggle,
    Interaction,
    ItemBack,
    ItemSummary,
    NavigationChoice,
)
from squid_ui.scene.model import ActionMode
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
    row: Step
    column: Step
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
    scope: ElementName = ElementName()
    """What names the elements of the component, `scope` or contextual content around this one."""
    depth: int = 0
    """How many steps of the reference lead to that scope."""

    @property
    def place(self) -> ElementName:
        """Name the element by its position, which is unique but changes when the element moves."""
        return replace(self.scope, path=(*self.scope.path, *self.reference.keys[self.depth :]))

    @property
    def name(self) -> ElementName:
        """Name the element by its key, or else by its position."""
        key = self.reference.keys[-1]
        return replace(self.scope, path=(key,)) if authored(key) else self.place

    @property
    def choice_handler(self) -> ChooseChoice[ContextT] | None:
        """Return the generated handler that ties a button to its owning choice group."""
        if isinstance(self.value, sem.Action) and isinstance(self.value.destination, sem.Press):
            handler = self.value.destination.handler
            if isinstance(handler, ChooseChoice):
                return handler
        return None


@dataclass(frozen=True)
class SemanticGraph[RenderTargetT, ContextT]:
    units: Mapping[SemanticRef, SemanticUnit[RenderTargetT, ContextT]]
    children: Mapping[SemanticRef, tuple[SemanticRef, ...]]

    @classmethod
    def of(
        cls, document: sem.Document[RenderTargetT, ContextT], *, consume: Callable[[], None] | None = None
    ) -> SemanticGraph[RenderTargetT, ContextT]:
        """Index a whole document."""
        return semantic_graph(
            sem.Group(document.children),
            root=Position("document") if document.key is None else document.key,
            consume=consume,
        )

    @cached_property
    def _atom_sets(self) -> dict[SemanticRef, frozenset[SemanticRef]]:
        return {}

    @cached_property
    def _control_ids(self) -> Mapping[SemanticRef, str]:
        """Short control IDs, leaving out those that several controls would share."""
        ids = {ref: name for ref, unit in self.units.items() if (name := self._control_id(unit)) is not None}
        counts = Counter(ids.values())
        return MappingProxyType({ref: name for ref, name in ids.items() if counts[name] == 1})

    def _control_id(self, unit: SemanticUnit[RenderTargetT, ContextT]) -> str | None:
        """Name a control by its key, or a part of another element by that element's key."""
        if choice := unit.choice_handler:
            return self.units[SemanticRef(choice.owner)].name.id(choice.key)
        match unit.value:
            case DisclosureToggle() | NavigationChoice() | ItemBack():
                assert unit.parent is not None
                return self.units[unit.parent].name.id(unit.reference.keys[-1])
            case sem.Items():
                return unit.name.id(Position("focus"))
            case (
                sem.Action() | sem.Toggle() | sem.FormTrigger() | sem.Navigation() | sem.Choices() | sem.EntityPicker()
            ):
                return unit.name.id()
            case NativeValue() if NativeTraits.of(unit.value).interaction is not None:
                return unit.name.id()
            case _:
                return None

    def control_id(self, reference: SemanticRef) -> str | None:
        """The short ID of a control, or None if it has none of its own."""
        return self._control_ids.get(reference)

    @cached_property
    def _atoms(self) -> tuple[tuple[SemanticRef, ...], Mapping[SemanticRef, int]]:
        """The atomic units in document order, and how many come before each unit."""
        atoms: list[SemanticRef] = []
        starts: dict[SemanticRef, int] = {}
        for ref, unit in self.units.items():
            starts[ref] = len(atoms)
            if unit.atomic:
                atoms.append(ref)
        return tuple(atoms), starts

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
        atoms, starts = self._atoms
        start = end = starts[root]
        while end < len(atoms) and atoms[end].keys[: len(root.keys)] == root.keys:
            end += 1
        result = frozenset(atoms[start:end])
        self._atom_sets[root] = result
        return result

    @property
    def leaves(self) -> frozenset[SemanticRef]:
        return frozenset(key for key, unit in self.units.items() if unit.atomic)


def _kind(node: object) -> str:
    """What `node` is, ignoring adaptations around it, as in ``choices``."""
    while isinstance(node, adaptations.Wrapper) and not isinstance(node, adaptations.Paged):
        node = node.node
    return type(node).__name__.lower()


def _require_key(node: object) -> None:
    """Refuse a control without a key if it runs presses made on an older drawing.

    Its place may since belong to another control, which would then run instead.
    """
    match node:
        case sem.FormTrigger():
            modes = [node.spec.mode]
        case (
            sem.Action()
            | sem.Toggle()
            | sem.Choices()
            | sem.EntityPicker()
            | sem.Navigation()
            | sem.Details()
            | sem.Items()
        ):
            owners = (getattr(node, field.name) for field in fields(node))
            modes = [owner.policy.mode for owner in owners if isinstance(owner, Controlled | sem.Press)]
        case _:
            return
    if any(mode is not ActionMode.EXCLUSIVE for mode in modes):
        label = getattr(node, "label", None) or getattr(node, "placeholder", None)
        name = _kind(node) if label is None else source_text(label, format="plain")
        message = f"{name!r} accepts presses made before a redraw, so it needs a key that says which control it is"
        raise LayoutError(message)


def _key(value: object) -> Step | None:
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
        case adaptations.Wrapper() if (key := _key(value.node)) is not None and authored(key):
            # A keyed row that moves stays the same row with or without a wrapper.
            return Wrapped(cast(Key, key))
        case _:
            return None


class GraphVisitor[RenderTargetT, ContextT](Protocol):
    def __call__(
        self,
        value: Renderable[Any, ContextT] | EmbeddedValue[ContextT],
        parent: SemanticRef | None,
        index: int,
        *,
        name: Step | None = None,
    ) -> None: ...


class SemanticIndexer[RenderTargetT, ContextT]:
    """Build source identities while a target supplies native structural edges."""

    visit: GraphVisitor[RenderTargetT, ContextT]

    def __init__(
        self,
        units: dict[SemanticRef, SemanticUnit[RenderTargetT, ContextT]],
        consume: Callable[[], None] | None,
        scope: tuple[ElementName, int],
    ) -> None:
        self.units = units
        self.consume = consume
        self.scope = scope

    def add(
        self,
        value: SemanticValue[RenderTargetT, ContextT],
        path: Path,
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
        self.units[reference] = SemanticUnit(reference, value, parent, atomic, placement, *self._scope(parent))
        return reference

    def _scope(self, parent: SemanticRef | None) -> tuple[ElementName, int]:
        """What names the elements directly inside `parent`, and how deep that is."""
        if parent is None:
            return self.scope
        unit = self.units[parent]
        match unit.value:
            case sem.ComponentPlacement(placement=placement):
                return ElementName(placement), len(parent.keys)
            case sem.Contextual() | sem.Scope():
                name = unit.name
                return ElementName((*name.scope, *name.path)), len(parent.keys)
            case _:
                return unit.scope, unit.depth


def semantic_graph[RenderTargetT, ContextT](
    node: Renderable[RenderTargetT, ContextT],
    *,
    root: Step | None = None,
    within: ElementName | None = None,
    consume: Callable[[], None] | None = None,
) -> SemanticGraph[RenderTargetT, ContextT]:
    """Index supported structure without lowering it or invoking application callbacks.

    Keys are scoped by their containers. A short reference is accepted only when
    unambiguous. Positional identities do not promise stability under reordering.
    Unsupported nodes are rejected rather than guessed atomic from their shape.

    Args:
        root: The step to give `node`, which then stays out of the names of the elements in it.
        within: What names the elements around `node`, when they are in another graph.
    """
    units: dict[SemanticRef, SemanticUnit[RenderTargetT, ContextT]] = {}

    indexer = SemanticIndexer[RenderTargetT, ContextT](
        units, consume, (within or ElementName(), 0 if root is None else 1)
    )
    add = indexer.add
    unkeyed: Counter[tuple[SemanticRef | None, str]] = Counter()

    def visit(
        value: Renderable[Any, ContextT] | EmbeddedValue[ContextT],
        parent: SemanticRef | None,
        index: int,
        *,
        name: Step | None = None,
    ) -> None:
        key = _key(value) if name is None else name
        if key is None:
            # Count elements of one kind, so that text added above a menu does not rename it.
            unkeyed[parent, _kind(value)] += 1
            _require_key(value)
            key = Position(_kind(value), unkeyed[parent, _kind(value)] - 1)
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
                    visit(sem.Group((branch,)), root, i, name=Position("fallback", i))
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
                    row_key = Position("row", i) if row.key is None else row.key
                    row_ref = add(row, (*rows.keys, row_key), rows, atomic=False)
                    for j, (column, cell) in enumerate(zip(value.columns.columns, row.cells, strict=True)):
                        column_key = Position("column", j) if column.key is None else column.key
                        add(TableCell(row_key, column_key, cell), (*row_ref.keys, column_key), row_ref, atomic=True)
            case sem.Media():
                root = add(value, path, parent, atomic=False)
                for i, item in enumerate(value.items):
                    visit(item, root, i)
            case sem.Figure():
                root = add(value, path, parent, atomic=False)
                visit(value.media, root, 0)
                if value.caption is not None:
                    add(sem.Paragraph(value.caption), (*path, Position("caption")), root, atomic=True)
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
                add(DisclosureToggle(value), (*path, Position("toggle")), root, atomic=True)
                for i, child in enumerate(value.children):
                    visit(child, root, i)
            case sem.Items():
                root = add(value, path, parent, atomic=False)
                for item in value.items:
                    branch = add(ItemBranch(value, item), (*path, item.key), root, atomic=False)
                    add(ItemSummary(value, item), (*branch.keys, Position("summary")), branch, atomic=True)
                    for i, child in enumerate(item.children):
                        visit(child, branch, i)
                add(ItemBack(value), (*path, Position("back")), root, atomic=True)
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
                    add(value.heading, (*path, Position("heading")), root, atomic=True, placement=Placement.HEADER)
                if isinstance(value, sem.Paginated):
                    header = add(
                        StructuralGroup("header"),
                        (*path, Position("header")),
                        root,
                        atomic=False,
                        placement=Placement.HEADER,
                    )
                    for i, child in enumerate(value.header):
                        visit(child, header, i)
                for i, child in enumerate(value.children):
                    visit(child, root, i)
                if isinstance(value, sem.Paginated) or (isinstance(value, sem.Section) and value.footer):
                    footer = add(
                        StructuralGroup("footer"),
                        (*path, Position("footer")),
                        root,
                        atomic=False,
                        placement=Placement.FOOTER,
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
    visit(node, None, 0, name=root)
    children: dict[SemanticRef, list[SemanticRef]] = {}
    for reference, unit in units.items():
        if consume is not None:
            consume()
        if unit.parent is not None:
            children.setdefault(unit.parent, []).append(reference)
    return SemanticGraph(
        MappingProxyType(units), MappingProxyType({ref: tuple(values) for ref, values in children.items()})
    )
