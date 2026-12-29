"""Compare certified layout inputs and identify the state a new render must refresh."""

from dataclasses import dataclass, field, fields, replace
from typing import Any

from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import Alternatives, TextPresentation
from squid_ui.authoring.semantic import Document
from squid_ui.interactions.ownership import Controlled
from squid_ui.native import NativeNode
from squid_ui.target_types import Renderable, Structure

type AllocationNode = (
    Renderable[Any, Any]
    | sem.Item[Any, Any]
    | sem.ActionRow[Any]
    | sem.Action[Any]
    | sem.Link
    | sem.Toggle[Any]
    | sem.FormTrigger[Any]
)


@dataclass(slots=True)
class AllocationMatch:
    """Changes that preserve page cuts. Control identities refer to the current document.

    This compares authored content only. The caller checks what the presentation state remembers,
    such as which details are open.
    """

    moved: bool = False
    rebind: set[int] = field(default_factory=set)

    @classmethod
    def compare(cls, previous: Document[Any, Any], current: Document[Any, Any]) -> AllocationMatch | None:
        match = cls()
        if previous.key != current.key or previous.assets != current.assets:
            return None
        return match if match.same_children(previous.children, current.children) else None

    def same_children(
        self,
        left: tuple[AllocationNode, ...],
        right: tuple[AllocationNode, ...],
    ) -> bool:
        return len(left) == len(right) and all(self.same_node(a, b) for a, b in zip(left, right, strict=True))

    def same_node(self, left: AllocationNode, right: AllocationNode) -> bool:
        if type(left) is not type(right):
            return False
        match left, right:
            case sem.Container() | sem.Details() | sem.Item() | adaptations.Wrapper() | sem.List(), _:
                # Compare metadata in place. Some classes reject empty child slots.
                layout = Structure.of(left).layout
                for item in fields(left):
                    if not item.compare:
                        continue
                    a, b = getattr(left, item.name), getattr(right, item.name)
                    if item.name in layout:
                        if isinstance(a, tuple):
                            if not self.same_children(a, b):
                                return False
                        elif not self.same_node(a, b):
                            return False
                    elif item.name == "page" and isinstance(left, sem.Paginated | adaptations.Paged | sem.List):
                        if a != b:
                            if (
                                not isinstance(a, Controlled)
                                or not isinstance(b, Controlled)
                                or a.on_change != b.on_change
                            ):
                                return False
                            self.moved = True
                    elif a != b:
                        return False
                return True
            case sem.Action(), sem.Action():
                before, after = left.destination, right.destination
                if (
                    isinstance(before, sem.Press)
                    and isinstance(after, sem.Press)
                    and before.handler is not after.handler
                ):
                    self.rebind.add(id(right))
                    return replace(left, destination=replace(before, handler=after.handler)) == right
                return left == right
            case (
                (sem.Toggle(on=before), sem.Toggle(on=after))
                | (sem.Choices(selection=before), sem.Choices(selection=after))
                | (sem.EntityPicker(selection=before), sem.EntityPicker(selection=after))
            ):
                if isinstance(before, sem.RoutedSelection) or isinstance(after, sem.RoutedSelection):
                    return left == right
                if before.policy != after.policy:
                    return False
                if before.on_change is not after.on_change:
                    self.rebind.add(id(right))
                return before.value == after.value and all(
                    getattr(left, item.name) == getattr(right, item.name)
                    for item in fields(left)
                    if item.compare and item.name not in ("on", "selection")
                )
            case sem.FormTrigger(), sem.FormTrigger():
                # Specs exclude validators and invalid-submit callbacks from equality.
                if left.spec is not right.spec:
                    self.rebind.add(id(right))
                return (
                    replace(left, spec=right.spec) == right
                    and replace(left.spec, on_submit=right.spec.on_submit) == right.spec
                )
            case sem.Actions(), sem.Actions():
                return replace(left, items=()) == replace(right, items=()) and self.same_children(
                    left.items, right.items
                )
            case sem.ActionRow(), sem.ActionRow():
                return replace(left, controls=()) == replace(right, controls=()) and self.same_children(
                    left.controls, right.controls
                )
            case sem.Items(), sem.Items():
                return replace(left, items=right.items) == right and self.same_children(left.items, right.items)
            case Alternatives(), Alternatives():
                # Alternate realizations can remap source identities. Until rebinding
                # carries that correspondence, their handlers remain allocation inputs.
                comparison = AllocationMatch()
                compatible = (
                    left.key == right.key
                    and left.priority == right.priority
                    and comparison.same_node(left.content, right.content)
                    and len(left.choices) == len(right.choices)
                    and all(
                        replace(a, node=sem.Group(())) == replace(b, node=sem.Group(()))
                        and comparison.same_node(a.node, b.node)
                        for a, b in zip(left.choices, right.choices, strict=True)
                    )
                    and not comparison.rebind
                )
                self.moved |= comparison.moved
                return compatible
            case sem.FallbackContent(), sem.FallbackContent():
                comparison = AllocationMatch()
                compatible = (
                    left.key == right.key
                    and comparison.same_node(left.primary, right.primary)
                    and comparison.same_children(left.alternates, right.alternates)
                    and not comparison.rebind
                )
                self.moved |= comparison.moved
                return compatible
            case _ if sem.is_semantic_leaf(left):
                return left == right
            case (
                sem.Fields()
                | sem.Media()
                | sem.Figure()
                | sem.Table()
                | sem.Link()
                | sem.Navigation()
                | TextPresentation(),
                _,
            ):
                return left == right
            case NativeNode(), NativeNode():
                return left.semantics.same_allocation(left, right, self)
            case _:
                return False
