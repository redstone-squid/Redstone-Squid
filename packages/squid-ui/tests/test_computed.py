"""Pull-based computeds: what they read, when they run, and what they keep alive."""

from typing import override

import pytest

from squid_reactivity import ReactiveCycleError
from squid_ui import Component, computed, state
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import DiscordTarget


class Counter(Component[DiscordTarget]):
    """A component whose computed bodies count their own runs."""

    first: int = state(0)
    second: int = state(0)
    flag: bool = state(True)

    @override
    def setup(self) -> None:
        self.runs: dict[str, int] = {}

    def _ran(self, name: str) -> None:
        self.runs[name] = self.runs.get(name, 0) + 1

    @override
    def render(self):
        return Text("")


class TestTracking:
    def test_a_conditional_dependency_is_the_branch_that_ran(self):
        class Panel(Counter):
            @computed
            def either(self) -> int:
                self._ran("either")
                return self.first if self.flag else self.second

        panel = Panel()
        assert panel.either == 0
        assert panel.runs["either"] == 1

        panel.second = 9  # not read while flag is True

        assert panel.either == 0
        assert panel.runs["either"] == 1

        panel.flag = False

        assert panel.either == 9
        assert panel.runs["either"] == 2


class TestWork:
    def test_a_diamond_recomputes_its_shared_node_once(self):
        class Panel(Counter):
            @computed
            def shared(self) -> int:
                self._ran("shared")
                return self.first + 1

            @computed
            def left(self) -> int:
                return self.shared * 2

            @computed
            def right(self) -> int:
                return self.shared * 3

            @computed
            def bottom(self) -> int:
                return self.left + self.right

        panel = Panel()
        assert panel.bottom == 5
        assert panel.runs["shared"] == 1

        panel.first = 1

        assert panel.bottom == 10
        assert panel.runs["shared"] == 2


class TestFailure:
    def test_a_computed_that_reads_itself_says_so(self):
        class Panel(Counter):
            @computed
            def loop(self) -> int:
                return self.loop

        with pytest.raises(ReactiveCycleError, match=r"cycle: Panel\.loop -> Panel\.loop"):
            _ = Panel().loop


class TestReferences:
    def test_a_reader_recomputes_when_the_source_it_kept_moves(self):
        class Source(Component[DiscordTarget]):
            count: int = state(0)

            @override
            def render(self):
                return Text("")

        class Reader(Component[DiscordTarget]):
            source: Source

            @override
            def setup(self) -> None:
                self.runs = 0

            @computed
            def doubled(self) -> int:
                self.runs += 1
                return self.source.count * 2

            @override
            def render(self):
                return Text("")

        source = Source()
        reader = Reader(source)
        assert reader.doubled == 0

        source.count = 4

        assert reader.doubled == 8
        assert reader.runs == 2
