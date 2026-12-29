"""Versioned Discord component snapshots and migrations."""

from collections.abc import Mapping
from dataclasses import KW_ONLY, replace
from typing import override

import pytest

import squid_ui as ui
from squid_ui import Component, state
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.durability import (
    ComponentRegistry,
    ComponentState,
    MessageRootState,
    MessageRootStateCodec,
    MessageRootStateError,
    migrate_component_state,
)
from squid_ui.ext.discord.primitives import Lines, Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render
from squid_ui.pages import PagePosition


class DurableChild(Component[ComponentsV2Target]):
    entries: tuple[str, ...] = state(factory=lambda: tuple(f"entry {index}" for index in range(6)), persist=True)

    @override
    def render(self):
        return Lines(self.entries).paged(key="items", page_size=2)


class DurableRoot(Component[ComponentsV2Target]):
    count: int = state(0, persist=True)
    transient: object = state(factory=object)

    @override
    def setup(self) -> None:
        self.child = DurableChild()

    @override
    def render(self):
        return [Text(f"count {self.count}"), self.child.keyed("child")]


def _registry(*, version: int = 1, migrations=None) -> ComponentRegistry:
    registry = ComponentRegistry()
    registry.register_component("counter", version=version, factory=DurableRoot, migrations=migrations)
    return registry


def test_component_tree_state_and_page_cursors_round_trip_as_canonical_json() -> None:
    root = DurableRoot()
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    commit_render(message_root)
    root.count = 7
    root.child.entries = (*root.child.entries, "entry 6")
    commit_render(message_root)
    message_root.presentation.move_cursor("child.items", PagePosition(page=2))

    snapshot = _registry().capture(message_root, "counter")
    encoded = MessageRootStateCodec.dumps(snapshot)
    restored = _registry().restore(MessageRootStateCodec.loads(encoded), access=Everyone(), timeout=None)
    commit_render(restored)
    restored_root = restored.component

    assert isinstance(restored_root, DurableRoot)
    assert restored_root.count == 7
    assert restored_root.child.entries[-1] == "entry 6"
    assert restored.presentation.cursor("child.items").position.page == 2
    assert "transient" not in next(component.state for component in snapshot.components if component.path == "$")
    assert encoded == MessageRootStateCodec.dumps(MessageRootStateCodec.loads(encoded))


def test_non_json_persistent_state_fails_at_capture_boundary() -> None:
    class Invalid(Component[ComponentsV2Target]):
        value: object = state(factory=object, persist=True)

        @override
        def render(self):
            return Text("invalid")

    registry = ComponentRegistry()
    registry.register_component("invalid", version=1, factory=Invalid)
    message_root = MessageRoot(Invalid(), access=Everyone(), timeout=None)
    commit_render(message_root)

    with pytest.raises(MessageRootStateError, match="not JSON serializable"):
        registry.capture(message_root, "invalid")


def test_version_mismatch_requires_a_sequential_migration() -> None:
    message_root = MessageRoot(DurableRoot(), access=Everyone(), timeout=None)
    commit_render(message_root)
    snapshot = _registry().capture(message_root, "counter")

    with pytest.raises(MessageRootStateError, match="no migration"):
        _registry(version=2).restore(snapshot, access=Everyone())

    migrated = _registry(
        version=2,
        migrations={1: lambda current: replace(current, component_version=2)},
    ).restore(snapshot, access=Everyone())
    assert isinstance(migrated.component, DurableRoot)


def _snapshot() -> MessageRootState:
    message_root = MessageRoot(DurableRoot(), access=Everyone(), timeout=None)
    commit_render(message_root)
    return _registry().capture(message_root, "counter")


def test_failed_transform_cannot_mutate_the_input_snapshot() -> None:
    snapshot = _snapshot()
    root_index = next(index for index, component in enumerate(snapshot.components) if component.path == "$")
    components = list(snapshot.components)
    components[root_index] = ComponentState("$", components[root_index].type_id, {"nested": {"value": 1}})
    snapshot = replace(snapshot, components=tuple(components))

    def mutate_then_fail(state: Mapping[str, object]) -> Mapping[str, object]:
        nested = state["nested"]
        assert isinstance(nested, dict)
        nested["value"] = 2
        raise RuntimeError("migration failed")

    with pytest.raises(RuntimeError, match="migration failed"):
        migrate_component_state(snapshot, "$", mutate_then_fail)

    root = next(component for component in snapshot.components if component.path == "$")
    assert root.state == {"nested": {"value": 1}}


class SharedDurableRoot(Component[ComponentsV2Target]):
    _: KW_ONLY
    shared: bool = True

    @override
    def setup(self) -> None:
        self.left = DurableChild()
        self.right = self.left if self.shared else DurableChild()

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target]:
        return self.left.keyed("left"), self.right.keyed("right")


def _shared_snapshot(*, shared: bool = True) -> MessageRootState:
    root = SharedDurableRoot(shared=shared)
    root.left.entries = ("saved", "two", "three", "four")
    message_root = MessageRoot(root, access=Everyone(), timeout=None)
    commit_render(message_root)
    message_root.presentation.move_cursor("left.items", PagePosition(page=1))
    registry = ComponentRegistry()
    registry.register_component("shared", version=1, factory=SharedDurableRoot)
    snapshot = registry.capture(message_root, "shared")
    message_root.runtime.finish()
    return MessageRootStateCodec.loads(MessageRootStateCodec.dumps(snapshot))


def test_shared_state_and_independent_cursors_round_trip() -> None:
    snapshot = _shared_snapshot()
    aliases = [item for item in snapshot.components if item.shared_with is not None]
    assert len(aliases) == 1
    assert aliases[0].path == "right"
    assert aliases[0].shared_with == "left"
    assert aliases[0].state == {}
    registry = ComponentRegistry()
    registry.register_component("shared", version=1, factory=SharedDurableRoot)
    restored = registry.restore(snapshot, access=Everyone(), timeout=None)
    commit_render(restored)
    assert isinstance(restored.component, SharedDurableRoot)
    assert restored.component.left is restored.component.right
    assert restored.component.left.entries[0] == "saved"
    assert restored.presentation.cursor("left.items").position.page == 1
    assert restored.presentation.cursor("right.items").position.page == 0
    restored.runtime.finish()


@pytest.mark.parametrize("shared_with", ["missing", "right", "$"])
def test_codec_rejects_invalid_alias_targets(shared_with: str) -> None:
    snapshot = _shared_snapshot()
    invalid = replace(
        snapshot,
        components=tuple(
            replace(item, shared_with=shared_with) if item.path == "right" else item for item in snapshot.components
        ),
    )
    with pytest.raises(MessageRootStateError, match="invalid shared component placement"):
        MessageRootStateCodec.loads(MessageRootStateCodec.dumps(invalid))
