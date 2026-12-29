"""Snapshot one message root's component and presentation state, and rebuild it.

ComponentRegistry names the recipes that rebuild a root's components, callbacks, access
policy, and host dependencies. MessageRootState is the versioned snapshot it captures and
restores; MessageRootStateCodec is that snapshot's canonical JSON form.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, ClassVar, Literal

from pydantic import ValidationError

from squid_reactivity import export_state, restore_state
from squid_ui.errors import SquidUiError
from squid_ui.ext.discord.durability._wire import (
    WireAddress,
    WireComponent,
    WireMount,
    WirePresentation,
    WireState,
    WireTarget,
)
from squid_ui.ext.discord.messages.payload import MessageMode
from squid_ui.ext.discord.messages.root import AnyMessageRoot, MessageRoot
from squid_ui.ext.discord.sessions import SessionKey
from squid_ui.ext.discord.target import DEFAULT_TARGETS, DISCORD_V2_DPY27, TargetRegistry
from squid_ui.pages import PagePosition
from squid_ui.paths import ROOT, ComponentPath
from squid_ui.presentation_state import CursorState, NodeValue, PresentationState
from squid_ui.runtime.definition import AnyComponent
from squid_ui.runtime.expansion import render_component_tree


class MessageRootStateError(SquidUiError, ValueError):
    """A snapshot is malformed, incompatible, or unsafe to restore."""


@dataclass(frozen=True, slots=True)
class ComponentState:
    """Persistable state for one component at its stable path in a rendered tree."""

    path: str
    type_id: str
    state: Mapping[str, object]
    shared_with: str | None = None
    """Canonical placement holding this instance's state; aliases carry empty state."""


@dataclass(frozen=True, slots=True)
class PresentationSnapshot:
    """Saved pagination and runtime-owned node values for a message root."""

    cursors: Mapping[str, CursorState]
    node_values: Mapping[str, NodeValue]


@dataclass(frozen=True, slots=True)
class MessageRootState:
    """A versioned component tree and presentation snapshot with its target identity.

    Callbacks, services, and access policy come from the registered restore recipe rather
    than this snapshot. Only component fields exported as persistent state are included.
    """

    protocol: int
    component_key: str
    component_version: int
    components: tuple[ComponentState, ...]
    presentation: PresentationSnapshot
    target_triple: str = DISCORD_V2_DPY27.triple
    target_version: int = DISCORD_V2_DPY27.version
    target_fingerprint: str = ""
    """Digest of the recorded target, including its limits.

    The same target name can be registered with different budgets. Recovery checks this
    fingerprint before reconstruction so saved state is not silently fitted to new limits.
    """
    target_adapter_capabilities: tuple[str, ...] = ()
    """Adapter capabilities recorded when the snapshot was captured."""


@dataclass(frozen=True, slots=True)
class DurableAddress:
    """The Discord message a durable mount reconnects to after a restart."""

    channel_id: int
    message_id: int
    guild_id: int | None = None
    mode: MessageMode | None = None
    """The message's component mode when it was promoted, or `None` in a record written before
    modes were stored. It decides whether the first edit after a restart clears legacy fields."""

    def to_wire(self) -> WireAddress:
        """The stored form, which keeps the frontend name and value map of older records."""
        values: dict[str, str | int] = {"channel_id": self.channel_id, "message_id": self.message_id}
        if self.guild_id is not None:
            values["guild_id"] = self.guild_id
        if self.mode is not None:
            values["mode"] = self.mode.value
        return WireAddress(frontend="discord", values=values)

    @classmethod
    def from_wire(cls, wire: WireAddress) -> DurableAddress:
        """Read a stored address, rejecting one that does not name a Discord message."""
        values = wire.values
        channel_id, message_id, guild_id = (values.get(name) for name in ("channel_id", "message_id", "guild_id"))
        mode = values.get("mode")
        if (
            wire.frontend != "discord"
            or not isinstance(channel_id, int)
            or not isinstance(message_id, int)
            or not (guild_id is None or isinstance(guild_id, int))
            or not (mode is None or mode in set(MessageMode))
            or not values.keys() <= {"channel_id", "message_id", "guild_id", "mode"}
        ):
            message = f"stored address {wire.model_dump()!r} does not name a Discord message"
            raise MessageRootStateError(message)
        return cls(channel_id, message_id, guild_id, None if mode is None else MessageMode(mode))


@dataclass(frozen=True, slots=True)
class DurableMessageRootRecord:
    """One mount's stored state plus the operational metadata recovery needs."""

    protocol: int
    state: MessageRootState
    address: DurableAddress
    expires_at: float | None = None


class DurableMessageRootCodec:
    """Canonical JSON codec for operational mount record protocol 1."""

    protocol: ClassVar[Literal[1]] = 1

    @classmethod
    def dumps(cls, record: DurableMessageRootRecord) -> str:
        if record.protocol != cls.protocol:
            message = f"unsupported durable mount record protocol {record.protocol}"
            raise MessageRootStateError(message)
        try:
            wire = WireMount(
                protocol=cls.protocol,
                state=MessageRootStateCodec.to_wire(record.state),
                address=record.address.to_wire(),
                expires_at=record.expires_at,
            )
            return json.dumps(
                wire.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
        except (TypeError, ValueError) as error:
            message = f"durable mount metadata is not JSON serializable: {error}"
            raise MessageRootStateError(message) from error

    @classmethod
    def loads(cls, payload: str) -> DurableMessageRootRecord:
        try:
            wire = WireMount.model_validate_json(payload)
        except ValidationError as error:
            raise MessageRootStateError(str(error)) from error
        return DurableMessageRootRecord(
            wire.protocol,
            MessageRootStateCodec.from_wire(wire.state),
            DurableAddress.from_wire(wire.address),
            wire.expires_at,
        )


class MessageRootStateCodec:
    """Canonical JSON codec for mount state protocol 1."""

    protocol: ClassVar[Literal[1]] = 1

    @classmethod
    def dumps(cls, state: MessageRootState) -> str:
        if state.protocol != cls.protocol:
            message = f"unsupported mount state protocol {state.protocol}"
            raise MessageRootStateError(message)
        try:
            wire = cls.to_wire(state)
            return json.dumps(
                wire.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
        except (TypeError, ValueError) as error:
            message = f"component state is not JSON serializable: {error}"
            raise MessageRootStateError(message) from error

    @classmethod
    def loads(cls, payload: str) -> MessageRootState:
        try:
            raw = json.loads(payload)
        except json.JSONDecodeError as error:
            raise MessageRootStateError(str(error)) from error
        if not isinstance(raw, dict):
            message = "mount state must be an object"
            raise MessageRootStateError(message)
        if raw.get("protocol") != cls.protocol:
            message = f"unsupported mount state protocol {raw.get('protocol')}"
            raise MessageRootStateError(message)
        try:
            return cls.from_wire(WireState.model_validate(raw))
        except ValidationError as error:
            raise MessageRootStateError(str(error)) from error

    @classmethod
    def to_wire(cls, state: MessageRootState) -> WireState:
        """Validate a snapshot and build its JSON contract without serializing it."""
        if state.protocol != cls.protocol:
            message = f"unsupported mount state protocol {state.protocol}"
            raise MessageRootStateError(message)
        return WireState(
            protocol=cls.protocol,
            component_key=state.component_key,
            component_version=state.component_version,
            components=[
                WireComponent(
                    path=component.path,
                    type_id=component.type_id,
                    state=dict(component.state),
                    shared_with=component.shared_with,
                )
                for component in state.components
            ],
            presentation=WirePresentation.model_validate(_presentation_to_dict(state.presentation)),
            target=WireTarget(
                triple=state.target_triple,
                version=state.target_version,
                fingerprint=state.target_fingerprint,
                adapter_capabilities=list(state.target_adapter_capabilities),
            ),
        )

    @classmethod
    def from_wire(cls, wire: WireState) -> MessageRootState:
        """Restore runtime snapshot values from a validated JSON contract."""
        components = tuple(
            ComponentState(item.path, item.type_id, item.state, item.shared_with) for item in wire.components
        )
        _validate_component_aliases(components)
        adapter_capabilities = wire.target.adapter_capabilities
        if adapter_capabilities != sorted(set(adapter_capabilities)):
            message = "mount state target adapter_capabilities must be sorted and unique"
            raise MessageRootStateError(message)
        return MessageRootState(
            wire.protocol,
            wire.component_key,
            wire.component_version,
            components,
            _presentation_from_wire(wire.presentation),
            wire.target.triple,
            wire.target.version,
            wire.target.fingerprint,
            tuple(adapter_capabilities),
        )


def _validate_component_aliases(components: Sequence[ComponentState]) -> None:
    by_path = {component.path: component for component in components}
    if len(by_path) != len(components):
        message = "duplicate component paths in mount state"
        raise MessageRootStateError(message)
    for component in components:
        if component.shared_with is None:
            continue
        canonical = by_path.get(component.shared_with)
        if (
            canonical is None
            or canonical.shared_with is not None
            or canonical.path == component.path
            or canonical.type_id != component.type_id
            or component.state
        ):
            message = f"invalid shared component placement {component.path!r}"
            raise MessageRootStateError(message)


def migrate_component_state(
    current: MessageRootState,
    path: str,
    transform: Callable[[Mapping[str, object]], Mapping[str, object]],
    *,
    type_id: str | None = None,
) -> MessageRootState:
    """Transform an instance's saved state through any placement and advance the root version."""
    isolated = MessageRootStateCodec.loads(MessageRootStateCodec.dumps(current))
    matches = [index for index, component in enumerate(isolated.components) if component.path == path]
    if len(matches) != 1:
        detail = "missing" if not matches else "duplicate"
        message = f"component path {path!r} is {detail} in the mount state"
        raise MessageRootStateError(message)
    if type_id == "":
        message = "component type identity must not be empty"
        raise MessageRootStateError(message)

    index = matches[0]
    if (canonical_path := current.components[index].shared_with) is not None:
        index = next(i for i, item in enumerate(current.components) if item.path == canonical_path)
    component = current.components[index]
    transformed = transform(isolated.components[index].state)
    if not isinstance(transformed, Mapping) or not all(isinstance(key, str) for key in transformed):
        message = "component migration result must be a mapping with string keys"
        raise MessageRootStateError(message)
    components = list(current.components)
    components[index] = ComponentState(
        component.path,
        component.type_id if type_id is None else type_id,
        dict(transformed),
    )
    if type_id is not None:
        components = [
            replace(item, type_id=type_id) if item.shared_with == component.path else item for item in components
        ]
    migrated = replace(
        current,
        component_version=current.component_version + 1,
        components=tuple(components),
    )
    MessageRootStateCodec.loads(MessageRootStateCodec.dumps(migrated))
    return migrated


def _presentation_to_dict(state: PresentationSnapshot) -> dict[str, object]:
    return {
        "cursors": {
            key: {
                "position": {
                    "anchor": cursor.position.anchor,
                    "offset": cursor.position.page,
                    "direction": "around",
                },
                "extent": cursor.extent,
                "fingerprint": cursor.fingerprint,
            }
            for key, cursor in state.cursors.items()
        },
        "node_values": dict(state.node_values),
    }


def _presentation_from_wire(wire: WirePresentation) -> PresentationSnapshot:
    return PresentationSnapshot(
        cursors={
            key: CursorState(
                PagePosition(item.position.anchor, item.position.offset),
                item.extent,
                item.fingerprint,
            )
            for key, item in wire.cursors.items()
        },
        node_values=dict(wire.node_values),
    )


@dataclass(frozen=True, slots=True)
class RestoreContext:
    """Stable operational facts available while a registered mount is reconstructed."""

    record_id: str
    session_key: SessionKey
    actor_id: int | None
    message_root_actor_id: int | None
    address: DurableAddress
    expires_at: float | None
    parent_id: str | None


type MessageRootStateMigration = Callable[[MessageRootState], MessageRootState]


@dataclass(frozen=True, slots=True)
class _Registration:
    version: int
    migrations: Mapping[int, MessageRootStateMigration]


@dataclass(frozen=True, slots=True)
class _ComponentRegistration(_Registration):
    factory: Callable[[], AnyComponent]


@dataclass(frozen=True, slots=True)
class _RootRegistration(_Registration):
    restore: Callable[[RestoreContext], MessageRoot]


class ComponentRegistry:
    """Host registry that restores known root components without dynamic imports."""

    def __init__(self) -> None:
        self._registrations: dict[str, _RootRegistration | _ComponentRegistration] = {}

    def has(self, key: str) -> bool:
        """Whether a restore recipe is registered under `key`."""
        return key in self._registrations

    def register_root(
        self,
        key: str,
        restore: Callable[[RestoreContext], MessageRoot],
        *,
        version: int,
        migrations: Mapping[int, MessageRootStateMigration] | None = None,
    ) -> None:
        """Register a durable root that restores its access policy and dependencies from context."""
        self._register(key, _RootRegistration(version, dict(migrations or {}), restore))

    def register_component(
        self,
        key: str,
        factory: Callable[[], AnyComponent],
        *,
        version: int,
        migrations: Mapping[int, MessageRootStateMigration] | None = None,
    ) -> None:
        """Register a component whose message-root options are supplied at restoration."""
        self._register(key, _ComponentRegistration(version, dict(migrations or {}), factory))

    def _register(self, key: str, registration: _RootRegistration | _ComponentRegistration) -> None:
        if not key or registration.version < 1:
            message = "durable component keys must be non-empty and versions positive"
            raise ValueError(message)
        if key in self._registrations:
            message = f"durable component {key!r} is already registered"
            raise ValueError(message)
        if any(source < 1 or source >= registration.version for source in registration.migrations):
            message = "snapshot migration sources must be positive versions below the registered version"
            raise ValueError(message)
        self._registrations[key] = registration

    def capture(self, message_root: AnyMessageRoot, component_key: str) -> MessageRootState:
        registration = self._registrations.get(component_key)
        if registration is None:
            message = f"durable component {component_key!r} is not registered"
            raise MessageRootStateError(message)
        if not message_root.runtime.components:
            message = "a mount must be built before it can be snapshotted"
            raise MessageRootStateError(message)
        canonical_paths: dict[AnyComponent, ComponentPath] = {}
        components: list[ComponentState] = []
        for path, component in sorted(message_root.runtime.components.items(), key=lambda item: str(item[0])):
            canonical = canonical_paths.get(component)
            components.append(
                ComponentState(
                    str(path),
                    _type_id(component),
                    export_state(component) if canonical is None else {},
                    None if canonical is None else str(canonical),
                )
            )
            canonical_paths.setdefault(component, path)
        snapshot = MessageRootState(
            MessageRootStateCodec.protocol,
            component_key,
            registration.version,
            tuple(components),
            PresentationSnapshot(
                dict(message_root.presentation.cursors),
                dict(message_root.presentation.node_values),
            ),
            message_root.target.triple,
            message_root.target.version,
            message_root.target.fingerprint,
            tuple(sorted(message_root.target.adapter_capabilities)),
        )
        MessageRootStateCodec.dumps(snapshot)
        return snapshot

    def restore(
        self,
        state: MessageRootState,
        context: RestoreContext | None = None,
        *,
        targets: TargetRegistry = DEFAULT_TARGETS,
        **message_root_options: Any,
    ) -> AnyMessageRoot:
        """Resolve the recorded target, migrate state, and reconstruct a mount without sending it.

        The reconstructed tree must match component paths, types, and shared instance relationships. The
        host owns access policy and services through its recipe. Custom restore callbacks and
        explicit target overrides must return a mount configured for the resolved target;
        this method does not recheck the returned mount's target.
        """
        target = targets.resolve(
            state.target_triple,
            state.target_version,
            state.target_fingerprint,
            state.target_adapter_capabilities,
        )
        message_root_options.setdefault("target", target)
        registration = self._registrations.get(state.component_key)
        if registration is None:
            message = f"durable component {state.component_key!r} is not registered"
            raise MessageRootStateError(message)
        state = self._migrate(state, registration)
        _validate_component_aliases(state.components)
        by_path = {component.path: component for component in state.components}
        if isinstance(registration, _RootRegistration):
            if context is None:
                message = f"durable component {state.component_key!r} requires a restore context"
                raise MessageRootStateError(message)
            message_root = registration.restore(context)
            root = message_root.component
        else:
            root = registration.factory()
            message_root = MessageRoot(root, **message_root_options)
        root_snapshot = by_path.get(str(ROOT))
        if root_snapshot is None:
            message = "mount state has no root component"
            raise MessageRootStateError(message)
        _restore_component(root, root_snapshot)
        message_root.presentation = PresentationState(
            cursors=dict(state.presentation.cursors),
            node_values=dict(state.presentation.node_values),
        )
        with message_root.presentation_scope():
            tree = render_component_tree(root, runtime=message_root.runtime, context=dict(message_root.runtime.context))
        placed = {str(path): component for path, component in tree.components.items()}
        if by_path.keys() != placed.keys():
            message = "restored component tree does not match the state paths"
            raise MessageRootStateError(message)
        canonical_instances: set[AnyComponent] = set()
        for path, component in placed.items():
            snapshot = by_path[path]
            if snapshot.shared_with is not None:
                if placed[snapshot.shared_with] is not component:
                    message = f"restored placement {path!r} does not share its saved component instance"
                    raise MessageRootStateError(message)
            else:
                if component in canonical_instances:
                    message = f"restored placement {path!r} unexpectedly shares a component instance"
                    raise MessageRootStateError(message)
                canonical_instances.add(component)
                if path != str(ROOT):
                    _restore_component(component, snapshot)
        return message_root

    @staticmethod
    def _migrate(state: MessageRootState, registration: _Registration) -> MessageRootState:
        current = state
        while current.component_version < registration.version:
            migration = registration.migrations.get(current.component_version)
            if migration is None:
                message = (
                    f"durable component {current.component_key!r} has no migration from "
                    f"version {current.component_version}"
                )
                raise MessageRootStateError(message)
            source_version = current.component_version
            migrated = migration(current)
            if (
                migrated.protocol != MessageRootStateCodec.protocol
                or migrated.component_key != current.component_key
                or migrated.component_version != source_version + 1
            ):
                message = f"state migration from version {source_version} must produce version {source_version + 1}"
                raise MessageRootStateError(message)
            MessageRootStateCodec.dumps(migrated)
            current = MessageRootStateCodec.loads(MessageRootStateCodec.dumps(migrated))
        if current.component_version != registration.version:
            message = (
                f"durable component {current.component_key!r} state version "
                f"{current.component_version} is newer than registered version {registration.version}"
            )
            raise MessageRootStateError(message)
        return current


def _restore_component(component: AnyComponent, state: ComponentState) -> None:
    expected = _type_id(component)
    if state.type_id != expected:
        message = f"component at {state.path!r} changed type from {state.type_id!r} to {expected!r}"
        raise MessageRootStateError(message)
    try:
        restore_state(component, state.state)
    except ValueError as error:
        raise MessageRootStateError(str(error)) from error


def _type_id(component: AnyComponent) -> str:
    """Return the stable module-qualified identity of a component class."""
    cls = type(component)
    return f"{cls.__module__}:{cls.__qualname__}"
