"""One runtime candidate owns subscriptions and the revision captured for delivery."""

from typing import override

import pytest

import squid_ui as ui
from squid_reactivity.topics import CellAddress
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.paths import ROOT
from squid_ui.runtime.owner import ComponentRuntime


class Model(ui.Reactive):
    value: int = ui.state(0)


class Panel(ui.Component[ComponentsV2Target]):
    initial: Model
    model: Model = ui.state(opaque=True)

    @override
    def setup(self) -> None:
        self.model = self.initial

    @override
    def render(self) -> Text:
        return Text(str(self.model.value))


def test_candidate_preserves_changes_during_delivery_without_a_separate_revision() -> None:
    model = Model()
    runtime = ComponentRuntime(Panel(model))
    candidate = runtime.prepare()
    assert runtime.prepare(reuse_committed=True) is candidate
    model.value = 1
    runtime.commit(candidate)

    assert candidate.settled
    assert runtime.dirty
    assert runtime.prepare(reuse_committed=True).tree.nodes == (Text("1"),)
    with pytest.raises(LayoutInvariantError, match="already settled"):
        runtime.commit(candidate)
    runtime.finish()


def test_superseded_candidate_cannot_release_its_successors_subscriptions() -> None:
    first, second, third = Model(), Model(), Model()
    panel = Panel(first)
    runtime = ComponentRuntime(panel)
    runtime.commit(runtime.prepare())
    panel.model = second
    abandoned = runtime.prepare()
    panel.model = third
    successor = runtime.prepare()

    assert abandoned.settled
    assert CellAddress(first, "value") in runtime.subscriptions.subscribed_addresses
    assert CellAddress(second, "value") not in runtime.subscriptions.subscribed_addresses
    assert CellAddress(third, "value") in runtime.subscriptions.subscribed_addresses
    with pytest.raises(LayoutInvariantError, match="already settled"):
        runtime.discard(abandoned)
    runtime.discard(successor)
    assert CellAddress(first, "value") in runtime.subscriptions.subscribed_addresses
    assert CellAddress(third, "value") not in runtime.subscriptions.subscribed_addresses
    runtime.finish()


def test_finish_discards_an_outstanding_candidate() -> None:
    runtime = ComponentRuntime(Panel(Model()))
    runtime.commit(runtime.prepare())
    scope = runtime.placements.selected.get(ROOT)
    assert scope is not None
    candidate = runtime.prepare()
    runtime.finish()
    assert candidate.settled
    assert not scope.active
    assert runtime.placements.selected.get(ROOT) is None
    assert runtime.subscriptions.subscribed_addresses == ()
    with pytest.raises(LayoutInvariantError, match="already settled"):
        runtime.commit(candidate)


def test_mount_failure_leaves_the_delivered_candidate_committed() -> None:
    class Broken(Panel):
        @override
        def on_mount(self) -> None:
            raise ValueError("mount failed")

    model = Model()
    runtime = ComponentRuntime(Broken(model))  # type: ignore
    candidate = runtime.prepare()
    errors = runtime.commit(candidate)
    assert errors is not None
    (error,) = errors.exceptions
    assert isinstance(error, ValueError)
    assert str(error) == "mount failed"
    assert candidate.settled
    assert CellAddress(model, "value") in runtime.subscriptions.committed
    with pytest.raises(LayoutInvariantError, match="already settled"):
        runtime.discard(candidate)
    model.value = 1
    assert runtime.dirty
    runtime.finish()


def test_discovery_candidate_must_be_discarded_instead_of_committed() -> None:
    class Parent(ui.Component[ComponentsV2Target]):
        @override
        def setup(self) -> None:
            self.child = Panel(Model())

        @override
        def render(self) -> ui.LayoutNode[ComponentsV2Target]:
            return self.child.keyed("child")

    runtime = ComponentRuntime(Parent())
    candidate = runtime.prepare(defer=lambda _: True)
    with pytest.raises(LayoutInvariantError, match="discovery render"):
        runtime.commit(candidate)
    assert not candidate.settled
    runtime.discard(candidate)
    assert candidate.settled
    runtime.finish()


def test_terminal_candidate_can_only_be_discarded() -> None:
    runtime = ComponentRuntime(Panel(Model()))
    runtime.commit(runtime.prepare())
    candidate = runtime.prepare(terminal=True)
    assert candidate.tree.nodes == (Text("0"),)
    with pytest.raises(LayoutInvariantError, match="terminal render"):
        runtime.commit(candidate)
    runtime.discard(candidate)
    assert runtime.components == {ROOT: runtime.root}
    runtime.finish()
