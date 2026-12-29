"""Bind state() declarations to storage on each Reactive instance.

Each _State descriptor finds its instance's _Cell for reads and assignments.
The transaction engine's _write() stages or publishes the assignment. Both
paths return to Reactive._state_changed() after publication to notify field
subscribers and call the model's on_state_commit() once for the changed fields.
"""

import functools
from collections.abc import Callable, Collection, Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Any, ClassVar, Literal, Self, overload, override

from squid_reactivity._access import ReactiveStateOwner, _active, _check_write
from squid_reactivity._cells import _MISSING, CellAddress, SubscriberRegistry, _Cell, _Missing
from squid_reactivity._errors import ReactiveWriteError, UndeclaredStateError
from squid_reactivity._tracking import FRAME, Dependencies, _equal, untracked
from squid_reactivity.transactions import transaction
from squid_reactivity.transactions._engine import _write


class Reactive(ReactiveStateOwner):
    """A model with tracked fields, cached computations, and transaction-aware writes.

    Declare fields with state() and derived properties with @computed. Consumers can
    capture reads and subscribe to the resulting addresses through Subscriptions.
    Fields without defaults must be assigned before initialization finishes.

    Construction may assign ordinary attributes. Later writes inside a transaction
    must target declared state so failure can discard them. Use mutated() to notify
    readers after changing an opaque collaborator in place; rollback can discard that
    notification, but cannot undo the collaborator's mutation.
    """

    _reactive_subscribers: SubscriberRegistry

    _state_descriptors: ClassVar[dict[str, _State[Any]]] = {}
    _field_order: ClassVar[dict[str, int]] = {}
    _opaque_state: ClassVar[tuple[tuple[str, _State[Any]], ...]] = ()
    _reactive_internal_attributes: ClassVar[frozenset[str]] = frozenset()

    def __new__(cls, *args: Any, **kwargs: Any) -> Self:
        instance = super().__new__(cls)
        # Subclasses can initialize their own inputs without calling a base initializer.
        object.__setattr__(instance, "_reactive_subscribers", {})
        object.__setattr__(instance, "_reactive_initialization", FRAME.get().read_only)
        if current := _active():
            current.note_born(instance)
        return instance

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        declared = _descriptors(cls, _State)
        cls._state_descriptors = declared
        cls._field_order = {name: index for index, name in enumerate(declared)}
        cls._opaque_state = tuple((name, descriptor) for name, descriptor in declared.items() if descriptor.opaque)
        required = tuple((name, descriptor) for name, descriptor in declared.items() if not descriptor.has_initial)
        cls.__init__ = _checked_init(cls.__init__, required)

    @override
    def __setattr__(self, name: str, value: Any) -> None:
        self._check_attribute_write(name)
        object.__setattr__(self, name, value)

    @override
    def __delattr__(self, name: str) -> None:
        self._check_attribute_write(name)
        object.__delattr__(self, name)

    def _check_attribute_write(self, name: str) -> None:
        """Only declared fields can be restored if the transaction fails."""
        current = _active()
        if (
            current is None
            or name in type(self)._state_descriptors
            or name in type(self)._reactive_internal_attributes
            or current.created(self)
        ):
            return
        label = f"{type(self).__name__}.{name}"
        if current.write_block is not None:
            message = f"{current.write_block} ({label})"
            raise ReactiveWriteError(message)
        if current.readonly:
            message = f"read-only transactions cannot write reactive state ({label})"
            raise ReactiveWriteError(message)
        message = (
            f"{label} is not declared state. A transaction cannot roll back changes to this attribute "
            "or notify its readers. Declare it with state()."
        )
        raise UndeclaredStateError(message)

    def mutated(self, collaborator: object) -> None:
        """Notify readers after changing an object held in an opaque state field.

        Inside a transaction, notification waits for commit and is discarded on rollback.
        The object's in-place mutation itself is not reversible.
        """
        with untracked():
            holders = [
                (name, descriptor)
                for name, descriptor in type(self)._opaque_state
                if descriptor.is_set(self) and descriptor.__get__(self) is collaborator
            ]
        if not holders:
            message = f"no opaque state on {type(self).__name__} holds {collaborator!r}"
            raise TypeError(message)
        if len(holders) > 1:
            names = ", ".join(name for name, _ in holders)
            message = f"{type(self).__name__} holds {collaborator!r} in more than one field ({names})"
            raise TypeError(message)
        _, descriptor = holders[0]
        # No notification of its own: the staged write carries one, delivered at the commit
        # outside a transaction and at `finalize_commit` inside one.
        descriptor.mutated(self)

    def on_state_commit(self, names: frozenset[str]) -> None:
        """React after state fields publish together. `names` holds their declared field names."""

    def on_state_rollback(self) -> None:
        """React after this model's staged writes are discarded."""

    @override
    def _state_changed(self, addresses: Collection[CellAddress]) -> None:
        if len(addresses) == 1:
            address = next(iter(addresses))
            if address.name in self._reactive_subscribers:
                address.publish()
            self.on_state_commit(frozenset((address.name,)))
            return
        if self._reactive_subscribers:
            # Notify in declaration order even when writes were staged in another order.
            order = type(self)._field_order
            for address in sorted(addresses, key=lambda address: order[address.name]):
                address.publish()
        self.on_state_commit(frozenset(address.name for address in addresses))

    @override
    def _state_rolled_back(self) -> None:
        self.on_state_rollback()


class _State[ValueT]:
    """Define one field and manage its per-instance cell, defaults, and assignments."""

    def __init__(
        self,
        default: ValueT | _Missing = _MISSING,
        *,
        factory: Callable[[], ValueT] | None = None,
        persist: bool = False,
        opaque: bool = False,
    ) -> None:
        if default is not _MISSING and factory is not None:
            message = "state accepts either a default or a factory, not both"
            raise TypeError(message)
        if opaque and persist:
            message = "opaque state cannot be persisted; it is not serializable by assumption"
            raise TypeError(message)
        self._default = default
        self._factory = factory
        self._name = ""
        self.public_name = ""
        self.opaque = opaque
        self.persist = persist

    def __set_name__(self, owner: type, name: str) -> None:
        self._name = f"__state_{name}"
        self.public_name = name

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> _State[ValueT]: ...

    @overload
    def __get__(self, instance: ReactiveStateOwner, owner: type | None = None) -> ValueT: ...

    def __get__(self, instance: ReactiveStateOwner | None, owner: type | None = None) -> ValueT | _State[ValueT]:
        if instance is None:
            return self
        cell: _Cell[ValueT] | None = instance.__dict__.get(self._name)
        if cell is None:
            # Even a failed read must be tracked, so the first assignment reaches its reader.
            cell = self.cell(instance)
        # `read()` answers with this transaction's staged value wherever it has one, so a slot the
        # transaction emptied reads as empty rather than handing back the sentinel that spells it.
        held = cell.read()
        if held is not _MISSING:
            return held
        if not self.has_initial:
            message = f"{type(instance).__name__}.{self.public_name} was never assigned"
            raise AttributeError(message)
        current = _active()
        emptied = None if current is None else current.staged(cell)
        if emptied is None:
            # Materializing a default is not a write: no version bump, no invalidation.
            cell.value = self._initial(instance)
            value = cell.read()
            assert value is not _MISSING
            return value
        # The transaction in flight emptied this slot. Empty reads as the declared default, kept
        # with the staged write so every read in the transaction sees the same object. It is not
        # installed over the committed value: outside the transaction the committed value is
        # still what everyone sees, and the commit is about to remove it, not replace it.
        if emptied.default is _MISSING:
            emptied.default = self._initial(instance)
        return emptied.default

    def __set__(self, instance: ReactiveStateOwner, value: ValueT) -> None:
        _check_write(instance, self.public_name)
        cell: _Cell[ValueT] | None = instance.__dict__.get(self._name)
        if cell is not None:
            held = cell.peek()
            # Opaque fields compare by identity: their values are collaborators, and `==` on
            # one is the author's code, not a cheap settled-value check.
            if held is value if self.opaque else _equal(held, value):
                return
        else:
            cell = self.cell(instance)
        _write(instance, self._name, cell, value)

    def __delete__(self, instance: ReactiveStateOwner) -> None:
        """Reject deletion and direct callers to reset the field by assignment.

        History can still restore an unassigned slot through the internal write
        path, preserving its identity and version.
        """
        message = (
            f"{type(instance).__name__}.{self.public_name} cannot be deleted; a state field is "
            f"reset, not removed. Assign the value it should hold instead."
        )
        raise AttributeError(message)

    @property
    def has_initial(self) -> bool:
        return self._default is not _MISSING or self._factory is not None

    def cell(self, instance: ReactiveStateOwner) -> _Cell[ValueT]:
        """Return this field's storage on `instance`, empty until something assigns it."""
        cell: _Cell[ValueT] | None = instance.__dict__.get(self._name)
        if cell is None:
            cell = instance.__dict__[self._name] = _Cell[ValueT](address=CellAddress(instance, self.public_name))
        return cell

    def is_set(self, instance: ReactiveStateOwner) -> bool:
        """Whether this field currently holds a value of its own rather than its default."""
        cell: _Cell[ValueT] | None = instance.__dict__.get(self._name)
        return cell is not None and cell.peek() is not _MISSING

    def mutated(self, instance: ReactiveStateOwner) -> None:
        """Stage a version change for an opaque value that was mutated in place.

        The mutation itself cannot be undone. Staging delays its notification until
        commit, so a failed transaction does not publish a change notification. Bypass
        __set__ because its identity comparison would discard this same-object write.
        """
        cell = self.cell(instance)
        reversible = cell.reversible
        cell.reversible = False
        try:
            _write(instance, self._name, cell, cell.peek())
        finally:
            cell.reversible = reversible

    def _initial(self, instance: ReactiveStateOwner) -> ValueT:
        if self._factory is None:
            # No copy: a state value is replaced, never mutated, so instances may share it.
            assert self._default is not _MISSING
            return self._default
        return self._factory()


@overload
def state[KeyT, ValueT](
    default: dict[KeyT, ValueT],
    *,
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> Mapping[KeyT, ValueT]: ...


@overload
def state[ValueT](
    default: list[ValueT],
    *,
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> Sequence[ValueT]: ...


@overload
def state[ValueT](
    default: set[ValueT],
    *,
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> AbstractSet[ValueT]: ...


@overload
def state[ValueT](
    default: ValueT,
    *,
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> ValueT: ...


@overload
def state[KeyT, ValueT](
    *,
    factory: Callable[[], dict[KeyT, ValueT]],
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> Mapping[KeyT, ValueT]: ...


@overload
def state[ValueT](
    *,
    factory: Callable[[], list[ValueT]],
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> Sequence[ValueT]: ...


@overload
def state[ValueT](
    *,
    factory: Callable[[], set[ValueT]],
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> AbstractSet[ValueT]: ...


@overload
def state[ValueT](
    *,
    factory: Callable[[], ValueT],
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> ValueT: ...


@overload
def state(*, persist: bool = False, opaque: bool = False, init: Literal[False] = False) -> Any: ...


def state(
    default: Any = _MISSING,
    *,
    factory: Callable[[], Any] | None = None,
    persist: bool = False,
    opaque: bool = False,
    init: Literal[False] = False,
) -> Any:
    """Declare a reactive field whose assignments participate in transactions.

    Supply either a default or a factory, or leave both out and assign the field
    in __init__. The factory runs when an unassigned field is first read.

    Replace ordinary values rather than mutate them in place. For example, use
    ``self.items = (*self.items, item)`` to notify readers of an added item.
    Collection overloads expose read-only interfaces to type checkers, but the
    actual stored objects are not wrapped or copied.

    Args:
        default: Initial value, shared by reference across instances.
        factory: Build an initial value for each instance on demand.
        persist: Include the field in export_state() and accept it in restore_state().
            Code that saves a model stores only these fields, so their values must
            survive that code's serialization.
        init: Tells type checkers that the field is not an argument of ``__init__``.
        opaque: Hold a collaborator such as a service or session. Compare changes
            by identity. An opaque field cannot be persisted.
    """
    return _State(default, factory=factory, persist=persist, opaque=opaque)


def declared_cells(owner: ReactiveStateOwner) -> Dependencies:
    """Return all declared cells and their current versions.

    Resources use these as initial dependencies when replace supplies a value
    before the loader has run. The first load records the actual dependencies.
    """
    presumed = Dependencies()
    for descriptor in _state_fields(owner).values():
        cell = descriptor.cell(owner)
        presumed.record(cell, cell.validated_version())
    return presumed


def export_state(owner: ReactiveStateOwner) -> dict[str, Any]:
    """Return the value of every persistent state descriptor that currently has one.

    A field with no value is left out but still recorded as a dependency, so a reader
    tracking the export hears about the field's first assignment.
    """
    exported: dict[str, Any] = {}
    for name, descriptor in _state_fields(owner).items():
        if not descriptor.persist:
            continue
        if descriptor.has_initial or descriptor.is_set(owner):
            exported[name] = getattr(owner, name)
        else:
            cell = descriptor.cell(owner)
            cell.track(cell.validated_version())
    return exported


def restore_state(owner: ReactiveStateOwner, values: Mapping[str, Any]) -> None:
    """Restore declared persistent state, rejecting stale or misspelled field names."""
    fields = _state_fields(owner)
    unknown = {name for name in values if name not in fields or not fields[name].persist}
    if unknown:
        message = f"snapshot has unknown state fields: {', '.join(sorted(unknown))}"
        raise ValueError(message)
    with transaction():
        for name, value in values.items():
            setattr(owner, name, _frozen(value))


def _checked_init(
    original: Callable[..., None],
    required: tuple[tuple[str, _State[Any]], ...],
) -> Callable[..., None]:
    """Wrap an initializer so required reactive state is assigned before it returns."""

    @functools.wraps(original)
    def __init__(self: Reactive, *args: Any, **kwargs: Any) -> None:
        try:
            original(self, *args, **kwargs)
            if type(self).__init__ is not __init__:
                return
            missing = sorted(name for name, descriptor in required if not descriptor.is_set(self))
            if missing:
                message = f"{type(self).__name__}.__init__ left declared state unassigned: {', '.join(missing)}"
                raise TypeError(message)
        finally:
            if type(self).__init__ is __init__:
                vars(self).pop("_reactive_initialization", None)

    return __init__


def _descriptors[DescriptorT](cls: type, kind: type[DescriptorT]) -> dict[str, DescriptorT]:
    """Keep declarations in base-first order, resolving overrides before filtering by kind."""
    declarations: dict[str, object] = {}
    for base in reversed(cls.__mro__):
        declarations.update(vars(base))
    return {name: value for name, value in declarations.items() if isinstance(value, kind)}


def _state_fields(owner: ReactiveStateOwner) -> dict[str, _State[Any]]:
    if isinstance(owner, Reactive):
        return type(owner)._state_descriptors
    return _descriptors(type(owner), _State)


def _frozen(value: Any) -> Any:
    """Return a restored snapshot value in the shape it was exported from.

    JSON has one sequence type, so an exported tuple comes back as a list. A field declared
    `Sequence` reads either; one declared `tuple[...]` needs the tuple back. Sequences
    inside mappings are converted too.
    """
    if isinstance(value, list | tuple):
        return tuple(_frozen(item) for item in value)
    if isinstance(value, dict):
        return {key: _frozen(item) for key, item in value.items()}
    return value
