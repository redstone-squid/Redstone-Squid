"""Models and components share dependency tracking without host metadata."""

import gc
import weakref
from typing import override

import pytest
from anyio.abc import TaskStatus

import squid_ui as ui
from squid_reactivity import Reactive, transaction
from squid_reactivity.topics import CellAddress
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.runtime import ManagedService
from squid_ui.runtime.owner import ComponentRuntime
from squid_ui.testing import find_all


class Search(ui.Reactive):
    query: str = ui.state("")

    @ui.computed
    def label(self) -> str:
        return self.query.strip().upper()


class Reader(ui.Component[ComponentsV2Target]):
    search: Search

    @override
    def setup(self) -> None:
        self.renders = 0

    @override
    def render(self) -> Text:
        self.renders += 1
        return Text(self.search.label)


def test_component_extends_the_public_reactive_base() -> None:
    assert ui.Reactive is Reactive
    assert issubclass(ui.Component, Reactive)
    assert not hasattr(ui.runtime, "Reactive")


def test_nested_model_invalidates_multiple_runtimes_without_a_bus() -> None:
    search = Search()
    readers = [Reader(search), Reader(search)]
    runtimes = [ComponentRuntime(reader) for reader in readers]
    for runtime in runtimes:
        runtime.commit(runtime.prepare())
    with transaction():
        search.query = " first "
    for runtime in runtimes:
        assert runtime.dirty
        tree_render = runtime.prepare(reuse_committed=True)
        tree = tree_render.tree
        assert tree.nodes == (Text("FIRST"),)
        runtime.commit(tree_render)
    runtimes[0].finish()
    search.query = "second"
    assert not runtimes[0].subscriptions.subscribed_addresses
    assert runtimes[1].dirty


def test_a_sibling_reading_component_state_is_invalidated_with_its_owner() -> None:
    class Source(ui.Component[ComponentsV2Target]):
        count: int = ui.state(0)

        @override
        def render(self) -> Text:
            return Text(str(self.count))

    source = Source()

    class Sibling(ui.Component[ComponentsV2Target]):
        @override
        def render(self) -> Text:
            return Text(f"also {source.count}")

    class Parent(ui.Component[ComponentsV2Target]):
        @override
        def setup(self) -> None:
            self.sibling = Sibling()

        @override
        def render(self):
            return [source.keyed("source"), self.sibling.keyed("sibling")]

    runtime = ComponentRuntime(Parent())
    runtime.commit(runtime.prepare())
    source.count = 1
    updated = runtime.prepare(reuse_committed=True).tree
    assert tuple(node.content for node in find_all(updated.nodes, Text)) == ("1", "also 1")


def test_discard_preserves_old_reads_and_releases_prospective_reads() -> None:
    first, second = Search(), Search()

    class Switch(ui.Component[ComponentsV2Target]):
        search: Search = ui.state(opaque=True)

        @override
        def setup(self) -> None:
            self.search = first

        @override
        def render(self) -> Text:
            return Text(self.search.label)

    panel = Switch()
    runtime = ComponentRuntime(panel)
    runtime.commit(runtime.prepare())
    panel.search = second
    candidate_render = runtime.prepare()
    assert CellAddress(first, "query") in runtime.subscriptions.subscribed_addresses
    assert CellAddress(second, "query") in runtime.subscriptions.subscribed_addresses
    runtime.discard(candidate_render)
    assert CellAddress(first, "query") in runtime.subscriptions.subscribed_addresses
    assert CellAddress(second, "query") not in runtime.subscriptions.subscribed_addresses
    runtime.commit(runtime.prepare())
    assert CellAddress(first, "query") not in runtime.subscriptions.subscribed_addresses
    assert CellAddress(second, "query") in runtime.subscriptions.subscribed_addresses


def test_a_retained_model_does_not_keep_an_abandoned_runtime_alive() -> None:
    search = Search()
    runtime = ComponentRuntime(Reader(search))
    runtime.commit(runtime.prepare())
    reference = weakref.ref(runtime)
    del runtime
    gc.collect()
    assert reference() is None
    search.query = "usable"


def test_models_created_in_an_action_need_no_super_initializer() -> None:
    class Model(ui.Reactive):
        value: int = ui.state()

        def __init__(self, value: int) -> None:
            self.value = value

    with transaction():
        model = Model(3)
    assert model.value == 3


def test_service_state_is_transactional_and_observed_by_multiple_readers() -> None:
    class Service(ManagedService, Search):
        @override
        async def run(self, *, task_status: TaskStatus[None]) -> None:
            task_status.started()

    service = Service()
    runtimes = [ComponentRuntime(Reader(service)), ComponentRuntime(Reader(service))]
    for runtime in runtimes:
        runtime.commit(runtime.prepare())
    with pytest.raises(ValueError), transaction():
        service.query = "discard"
        raise ValueError("discard")
    assert service.query == ""
    assert all(not runtime.dirty for runtime in runtimes)
    with transaction():
        service.query = "updated"
    assert all(runtime.dirty for runtime in runtimes)
    assert service.label == "UPDATED"
