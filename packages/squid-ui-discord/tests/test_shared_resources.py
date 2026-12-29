"""Computed values and resources declared on an `ui.Reactive` namespace.

Several message roots can read the same namespace. Computed values derive from its cells,
so readers follow those cells. A resource can also change when its asynchronous loader
finishes or its value is replaced; readers follow the resource's own address as well.
"""

from typing import override

import pytest

import squid_ui as ui
from squid_reactivity import transaction
from squid_reactivity.topics import CellAddress, LocalTopicBus
from squid_ui.ext.discord import Everyone, MessageRoot, testing
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, message_harness


class Prefs(ui.Reactive):
    first: str = ui.state("Ada")
    last: str = ui.state("Lovelace")
    unread: str = ui.state("not looked at")

    @ui.computed
    def full(self) -> str:
        return f"{self.first} {self.last}"


class Catalog(ui.Reactive):
    key: str = ui.state("k1")

    def __init__(
        self,
    ) -> None:
        self._loads = 0

    @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
    async def entries(self) -> str:
        self._loads += 1
        return f"{self.key}#{self._loads}"


class Reader(ui.Component[ComponentsV2Target]):
    catalog: Catalog

    @override
    def render(self):
        match self.catalog.entries.status:
            case ui.resources.Ready(value=value):
                return ui.paragraph(value)
            case _:
                return ui.paragraph("loading")


async def mounted(catalog: Catalog, scheduler: MessageRootScheduler, message: object) -> MessageRoot:
    """Send a reader and return its message root so the caller can keep it alive.

    The scheduler holds weak references to message roots. Retaining the returned root keeps
    garbage collection from ending its subscriptions before the test checks a refresh.
    """
    message_root = MessageRoot(Reader(catalog), access=Everyone(), scheduler=scheduler, timeout=None)
    await message_root.send(delivered_to(message))
    return message_root


@pytest.fixture
def bus() -> LocalTopicBus:
    return LocalTopicBus()


# --- Computed on a namespace ----------------------------------------------------------


def test_a_namespace_computed_derives_from_its_own_cells(bus: LocalTopicBus) -> None:
    prefs = Prefs()
    assert prefs.full == "Ada Lovelace"

    prefs.first = "Grace"

    assert prefs.full == "Grace Lovelace"


def test_two_namespaces_compute_independently(bus: LocalTopicBus) -> None:
    """The computed is per-instance, like the cells it reads: the handle is the state."""
    one, two = Prefs(), Prefs()

    one.first = "Grace"

    assert (one.full, two.full) == ("Grace Lovelace", "Ada Lovelace")


async def test_a_message_root_reading_a_namespace_computed_follows_the_cells_behind_it(
    bus: LocalTopicBus,
) -> None:
    """A computed carries no address: what moves is the cells, so those are what to follow."""
    scheduler = MessageRootScheduler(bus)
    prefs = Prefs()

    class Panel(ui.Component[ComponentsV2Target]):
        @override
        def render(self):
            return ui.paragraph(prefs.full)

    message = message_harness()
    message_root = MessageRoot(Panel(), access=Everyone(), scheduler=scheduler, timeout=None)
    await message_root.send(delivered_to(message))

    assert set(message_root.followed) == {CellAddress(prefs, "first"), CellAddress(prefs, "last")}

    with transaction():
        prefs.first = "Grace"
    await testing.drain(scheduler)
    await message_root.refresh()

    assert testing.payload_texts(message.edit.await_args.kwargs["view"]) == ["Grace Lovelace"]


# --- Resource on a namespace ----------------------------------------------------------


async def test_one_namespace_resource_loads_once_for_every_message_root_holding_it(
    bus: LocalTopicBus,
) -> None:
    scheduler = MessageRootScheduler(bus)
    catalog = Catalog()

    message_roots = [await mounted(catalog, scheduler, message_harness(message_id=message_id)) for message_id in (1, 2)]

    assert catalog._loads == 1, "the second mount shared the value rather than loading its own"
    assert len(message_roots) == 2


async def test_a_namespace_resource_is_followed_by_its_own_address(bus: LocalTopicBus) -> None:
    scheduler = MessageRootScheduler(bus)
    catalog = Catalog()
    reader = Reader(catalog)
    message_root = MessageRoot(reader, access=Everyone(), scheduler=scheduler, timeout=None)
    await message_root.send(delivered_to(message_harness()))

    followed = set(message_root.followed)

    # Both routes: the resource can be reloaded out of band, and it can be re-pended by the
    # cell its loader read. A reader depends on each of them.
    assert followed == {CellAddress(reader, "catalog"), CellAddress(catalog, "entries"), CellAddress(catalog, "key")}


async def test_an_out_of_band_reload_redraws_every_root(bus: LocalTopicBus) -> None:
    scheduler = MessageRootScheduler(bus)
    catalog = Catalog()
    messages = [message_harness(message_id=1), message_harness(message_id=2)]
    message_roots = [await mounted(catalog, scheduler, message) for message in messages]

    await catalog.entries.reload()
    await testing.drain(scheduler)

    assert [testing.payload_texts(message.edit.await_args.kwargs["view"]) for message in messages] == [
        ["k1#2"],
        ["k1#2"],
    ]
    assert all(message_root.followed for message_root in message_roots)


async def test_a_write_to_a_cell_the_loader_read_reloads_once_for_everyone(bus: LocalTopicBus) -> None:
    scheduler = MessageRootScheduler(bus)
    catalog = Catalog()
    messages = [message_harness(message_id=1), message_harness(message_id=2)]
    message_roots = [await mounted(catalog, scheduler, message) for message in messages]

    with transaction():
        catalog.key = "k2"
    await testing.drain(scheduler)
    await testing.drain(scheduler)

    assert catalog._loads == 2, "one reload served both mounts"
    assert all(message_root.followed for message_root in message_roots)
    assert [testing.payload_texts(message.edit.await_args.kwargs["view"]) for message in messages] == [
        ["k2#2"],
        ["k2#2"],
    ]


async def test_a_replace_publishes_when_its_action_commits(bus: LocalTopicBus) -> None:
    scheduler = MessageRootScheduler(bus)
    catalog = Catalog()
    message = message_harness()
    message_root = await mounted(catalog, scheduler, message)

    with transaction():
        catalog.entries.replace("installed")
    await testing.drain(scheduler)

    assert testing.payload_texts(message.edit.await_args.kwargs["view"]) == ["installed"]
    assert message_root.followed


async def test_a_rolled_back_replace_publishes_nothing(bus: LocalTopicBus) -> None:
    """A rolled-back replacement must not wake other message roots through the topic bus."""
    scheduler = MessageRootScheduler(bus)
    catalog = Catalog()
    message = message_harness()
    message_root = await mounted(catalog, scheduler, message)
    edits = message.edit.await_count

    with pytest.raises(RuntimeError), transaction():
        catalog.entries.replace("installed")
        failure = "handler failed"
        raise RuntimeError(failure)
    await testing.drain(scheduler)

    assert catalog.entries.value == "k1#1"
    assert message.edit.await_count == edits
    assert message_root.followed


def test_two_namespaces_hold_separate_resources(bus: LocalTopicBus) -> None:
    one, two = Catalog(), Catalog()

    assert one.entries is not two.entries
    assert one.entries.address != two.entries.address


def test_a_component_resource_has_an_identity_address() -> None:

    class Panel(ui.Component[ComponentsV2Target]):
        @ui.resource
        async def value(self) -> str:
            return "loaded"

        @override
        def render(self):
            return ui.paragraph("x")

    panel = Panel()
    assert panel.value.address == CellAddress(panel, "value")


# --- Declaration errors ---------------------------------------------------------------


async def test_models_can_use_scope_and_bus_as_domain_names() -> None:
    class Model(ui.Reactive):
        @ui.resource
        async def scope(self) -> str:
            return "x"

        @ui.computed
        def bus(self) -> str:
            return "y"

    model = Model()
    assert await model.scope.reload() == ui.resources.Ready("x")
    assert model.bus == "y"


async def test_failed_discovery_releases_new_model_reads() -> None:
    old, new = Prefs(), Prefs()

    class BrokenChild(ui.Component[ComponentsV2Target]):
        @override
        async def on_load(self) -> None:
            raise ValueError("load failed")

        @override
        def render(self):
            return ui.paragraph("unreachable")

    class Switch(ui.Component[ComponentsV2Target]):
        changed: bool = ui.state(False)

        @override
        def setup(self) -> None:
            self.child = BrokenChild()

        @override
        def render(self):
            if self.changed:
                return [ui.paragraph(new.full), self.child.keyed("child")]
            return ui.paragraph(old.full)

    panel = Switch()
    root = MessageRoot(panel, access=Everyone(), timeout=None)
    await root.send(delivered_to(message_harness()))
    panel.changed = True
    with pytest.raises(ValueError, match="load failed"):
        await root.refresh()
    assert CellAddress(old, "first") in root.followed
    assert CellAddress(new, "first") not in root.followed
    assert root.runtime.subscriptions.staged is None
