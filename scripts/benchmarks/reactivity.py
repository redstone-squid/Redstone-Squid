"""Measure warmed reactive graphs with uv run --locked python -m scripts.benchmarks.reactivity.

Each sample times a batch with cyclic GC disabled. Construction, initial reads and
subscription setup are excluded. Compare revisions using the same interpreter and
set PYTHONPATH to the desired squid-reactivity src directory.
"""

import gc
from collections.abc import Callable
from statistics import median
from timeit import Timer

import squid_reactivity
from squid_reactivity import Reactive, computed, effect, observe_reads, state, transaction


class Counter(Reactive):
    value: int = state(0)

    @computed
    def doubled(self) -> int:
        return self.value * 2


class Node(Reactive):
    def __init__(self, parents: tuple[Counter | Node, ...]) -> None:
        self.parents = parents

    @computed
    def doubled(self) -> int:
        total = 1
        for parent in self.parents:
            total += parent.doubled
        return total


class Selector(Reactive):
    alternate: bool = state(False)
    left: int = state(1)
    right: int = state(2)

    @computed
    def selected(self) -> int:
        return self.right if self.alternate else self.left


def measure(name: str, operation: Callable[[], object], iterations: int) -> None:
    timer = Timer(operation)
    timer.timeit(max(1, iterations // 10))
    gc.collect()
    samples = timer.repeat(repeat=7, number=iterations)
    print(f"{name},{iterations},{median(samples) * 1e6 / iterations:.3f}")


def independent(size: int) -> None:
    counters = [Counter() for _ in range(size)]
    unrelated = Counter()

    def scan() -> None:
        for counter in counters:
            _ = counter.doubled

    def validate() -> None:
        unrelated.value += 1
        scan()

    def update_one() -> None:
        first = counters[0]
        first.value += 1
        _ = first.doubled

    scan()
    measure(f"update-one/{size}", update_one, 500)
    measure(f"scan/{size}", scan, 20000 // size)
    measure(f"unrelated-write-and-scan/{size}", validate, 20000 // size)


def graph(name: str, source: Counter, tip: Node) -> None:
    unrelated = Counter()
    with observe_reads() as reads:
        initial = tip.doubled

    def update() -> None:
        source.value += 1
        _ = tip.doubled

    def validate() -> None:
        unrelated.value += 1
        _ = tip.doubled

    assert len(reads.addresses()) == 1
    measure(f"{name}/unrelated-write", validate, 150)
    assert tip.doubled == initial
    measure(f"{name}/update", update, 50)
    assert tip.doubled > initial
    measure(f"{name}/addresses", reads.addresses, 400)


def switch() -> None:
    selector = Selector()
    seen = 0

    def read() -> None:
        nonlocal seen
        seen = selector.selected

    def toggle() -> None:
        selector.alternate = not selector.alternate

    with effect(read):
        measure("switch/changed", toggle, 300)
        assert seen == selector.selected
        selector.right = selector.left
        measure("switch/equal", toggle, 300)
        assert seen == 1


def batch(size: int) -> None:
    counters = [Counter() for _ in range(size)]
    revision = 0

    def commit() -> None:
        nonlocal revision
        revision += 1
        with transaction():
            for counter in counters:
                counter.value = revision

    measure(f"transaction/{size}", commit, max(5, 500 // size))
    assert all(counter.value == revision for counter in counters)


def main() -> None:
    print(f"# {squid_reactivity.__file__}")
    print("case,iterations,median_us")
    counter = Counter()
    measure("cached-read", lambda: counter.doubled, 30000)
    for size in (10, 2000):
        independent(size)
    chain = Node((counter,))
    for _ in range(63):
        chain = Node((chain,))
    graph("chain-64", counter, chain)
    graph("diamond-64", counter, Node(tuple(Node((counter,)) for _ in range(64))))
    switch()
    for size in (1, 100, 1000):
        batch(size)


if __name__ == "__main__":
    main()
