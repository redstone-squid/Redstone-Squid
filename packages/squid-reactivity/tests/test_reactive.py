"""Reusable reactive objects notify consumers without host or bus injection."""

import gc
import weakref

import pytest

from squid_reactivity import Reactive, addresses, computed, export_state, restore_state, state, transaction
from squid_reactivity.diagnostics import inspect_model
from squid_reactivity.subscriptions import Subscriptions
from squid_reactivity.topics import CellAddress


class Search(Reactive):
    query: str = state("")

    @computed
    def normalized(self) -> str:
        return self.query.strip().lower()


def test_direct_observation_follows_computed_inputs_and_rollback() -> None:
    search = Search()
    seen = []
    subscription = Subscriptions(seen.append)
    subscription.stage(addresses(lambda: search.normalized))
    subscription.commit()
    with transaction():
        search.query = "first"
        search.query = " SECOND "
    assert seen == list(addresses(lambda: search.query))
    assert search.normalized == "second"
    with pytest.raises(ValueError), transaction():
        search.query = "discarded"
        raise ValueError("abort")
    assert len(seen) == 1
    assert search.normalized == "second"
    subscription.close()
    search.query = "closed"
    assert len(seen) == 1


def test_long_lived_source_does_not_retain_its_consumer() -> None:
    search = Search()

    class Consumer:
        def changed(self, address: object) -> None:
            pass

    consumer = Consumer()
    reference = weakref.ref(consumer)
    subscription = Subscriptions(consumer.changed)
    subscription.stage(addresses(lambda: search.query))
    subscription.commit()
    del consumer, subscription
    gc.collect()
    assert reference() is None
    search.query = "still usable"


def test_batched_field_notifications_follow_declaration_order() -> None:
    class Filter(Search):
        limit: int = state(0)

    model = Filter()
    seen: list[tuple[str, str, int]] = []

    def record(address: CellAddress) -> None:
        seen.append((address.name, model.query, model.limit))

    unsubscribers = [CellAddress(model, name).subscribe(record) for name in ("limit", "query")]
    with transaction():
        model.limit = 1
        model.query = "done"
        model.limit = 2
    assert seen == [("query", "done", 2), ("limit", "done", 2)]
    for unsubscribe in unsubscribers:
        unsubscribe()


def test_inherited_fields_use_the_derived_persistence_policy() -> None:
    class Preferences(Reactive):
        theme: str = state("light", persist=True)
        page: int = state(1, persist=True)

    class Session(Preferences):
        page: int = state(2)
        query: str = state("", persist=True)

    session = Session()
    assert tuple(inspect_model(session).cells) == ("theme", "page", "query")
    restore_state(session, {"theme": "dark", "query": "door"})
    assert export_state(session) == {"theme": "dark", "query": "door"}
    with pytest.raises(ValueError, match="page"):
        restore_state(session, {"theme": "light", "page": 3})
    assert session.theme == "dark"
    assert session.page == 2
    assert export_state(Preferences()) == {"theme": "light", "page": 1}
