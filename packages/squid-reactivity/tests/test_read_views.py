"""Computed caches preserve transaction isolation and read consistency policies."""

import weakref
from contextlib import nullcontext
from contextvars import Context, copy_context

import pytest

from squid_reactivity import Reactive, ReactiveConflictError, computed, observe_reads, state, transaction


class Model(Reactive):
    value: int = state(0)
    result: int = state(0)

    @computed
    def doubled(self) -> int:
        return self.value * 2

    @computed
    def nested(self) -> int:
        return self.doubled + 1


def test_independent_reader_cannot_see_an_overlay_through_a_computed() -> None:
    model = Model()
    with transaction():
        model.value = 10
        assert model.nested == 21
        assert Context().run(lambda: (model.value, model.nested)) == (0, 1)
        assert model.nested == 21
    assert model.nested == 21


def test_cached_read_then_write_still_detects_a_competing_write() -> None:
    model = Model()
    assert model.doubled == 0
    with pytest.raises(ReactiveConflictError), transaction():
        model.value = model.doubled + 1
        Context().run(setattr, model, "value", 5)
    assert model.value == 5


def test_interleaved_transactions_keep_their_own_cache() -> None:
    calls: list[int] = []

    class Counted(Model):
        @computed
        def counted(self) -> int:
            calls.append(self.value)
            return self.value

    model = Counted()

    def competing() -> None:
        with transaction():
            model.value = 20
            assert model.counted == 20

    with transaction():
        model.value = 10
        assert model.counted == 10
        Context().run(competing)
        assert model.counted == 10
    assert calls == [10, 20]
    assert model.counted == 10
    assert calls == [10, 20, 10]


@pytest.mark.parametrize("rollback", [False, True])
def test_closed_transactions_release_cached_values_even_in_copied_contexts(rollback: bool) -> None:
    class Value:
        pass

    class Owner(Reactive):
        @computed
        def box(self) -> Value:
            return Value()

    owner = Owner()
    with pytest.raises(ValueError, match="abort") if rollback else nullcontext(), transaction():
        reference = weakref.ref(owner.box)
        inherited = copy_context()
        assert reference() is not None
        if rollback:
            raise ValueError("abort")
    assert reference() is None
    assert inherited.run(lambda: owner.box) is owner.box


def test_rolled_back_write_cannot_match_a_future_commit() -> None:
    model = Model()
    abandoned = None
    with pytest.raises(ValueError), transaction():
        model.value = 10
        with observe_reads() as abandoned:
            assert model.value == 10
        raise ValueError
    model.value = 20
    assert abandoned is not None and not abandoned.current()
