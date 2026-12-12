"""Reactive namespaces: declaration, lifetime, staging, and the commit precondition."""

import contextvars
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import override

import pytest

from squid_reactivity import ReactiveConflictError, export_state, transaction
from squid_reactivity.subscriptions import Subscriptions
from squid_reactivity.topics import CellAddress, DependencyAddress
from squid_ui import Component, Reactive, computed, state
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import DiscordTarget


@dataclass(frozen=True, slots=True)
class Member:
    user_id: int
    guild_id: int


class Preferences(Reactive):
    theme: str = state("system")
    locale: str = state("en")


class Workspace(Reactive):
    theme: str = state("unrelated")
    selected: int | None = state(None)
    filters: tuple[str, ...] = state(())


type Follow = Callable[[CellAddress, Callable[[DependencyAddress], None]], Callable[[], None]]


@pytest.fixture
def follow() -> Iterator[Follow]:
    subscriptions: list[Subscriptions] = []

    def observe(address: CellAddress, callback: Callable[[DependencyAddress], None]) -> Callable[[], None]:
        subscription_set = Subscriptions(callback)
        subscription_set.stage([address])
        subscription_set.commit()
        subscriptions.append(subscription_set)

        def close() -> None:
            subscription_set.close()
            subscriptions.remove(subscription_set)

        return close

    yield observe
    for subscription_set in subscriptions:
        subscription_set.close()


@pytest.fixture
def here() -> Member:
    return Member(1, 2)


def test_two_handles_of_one_class_are_separate_state(follow: Follow) -> None:
    mine = Preferences()
    yours = Preferences()
    mine.theme = "dark"
    assert yours.theme == "system"


def test_explicit_persistence_uses_declared_fields() -> None:
    class Model(Reactive):
        saved: int = state(1, persist=True)
        transient: int = state(2)

    assert export_state(Model()) == {"saved": 1}


def _record(into: list[object]):
    def subscriber(topic: object) -> None:
        into.append(topic)

    return subscriber


async def test_writes_stage_and_publish_together(follow: Follow, here: Member) -> None:
    preferences = Preferences()
    workspace = Workspace()
    seen: list[object] = []
    for handle, name in ((preferences, "theme"), (workspace, "selected")):
        follow(CellAddress(handle, name), _record(seen))
    with transaction():
        preferences.theme = "dark"
        assert preferences.theme == "dark", "an action reads its own writes"
        workspace.selected = 7
        assert seen == [], "nothing is published while the action is still running"
    assert len(seen) == 2


def test_a_staged_write_is_not_visible_to_another_reader(follow: Follow, here: Member) -> None:
    preferences = Preferences()
    observed: list[str] = []
    with transaction():
        preferences.theme = "dark"
        observed.append(elsewhere(lambda: preferences.theme))
    assert observed == ["system"], "no dirty reads: another task never sees a staged value"
    assert preferences.theme == "dark"


def elsewhere[ValueT](what: Callable[[], ValueT]) -> ValueT:
    """Run a synchronous read or write in a fresh context with no ambient transaction.

    This simulates an unrelated handler without scheduling a task. A task spawned inside
    the current transaction would normally inherit its context instead.
    """
    return contextvars.Context().run(what)


async def test_a_failed_action_leaks_no_staged_value(follow: Follow, here: Member) -> None:
    preferences = Preferences()
    seen: list[object] = []
    follow(CellAddress(preferences, "theme"), _record(seen))
    with pytest.raises(RuntimeError, match="handler failed"), transaction():
        preferences.theme = "dark"
        message = "handler failed"
        raise RuntimeError(message)
    assert preferences.theme == "system"
    assert seen == []


def test_a_read_and_written_cell_conflicts_when_it_moves(follow: Follow, here: Member) -> None:
    workspace = Workspace()
    conflict = r"\.filters changed"
    with pytest.raises(ReactiveConflictError, match=conflict), transaction():
        workspace.filters = (*workspace.filters, "mine")
        _write_from_elsewhere(workspace, "filters", ("theirs",))
    assert workspace.filters == ("theirs",), "the losing action published nothing"


def _write_from_elsewhere(handle: Reactive, name: str, value: object) -> None:
    """Commit a value the way another task's action would, around this transaction."""
    elsewhere(lambda: setattr(handle, name, value))


def test_a_conflict_publishes_nothing_at_all(follow: Follow, here: Member) -> None:
    preferences = Preferences()
    workspace = Workspace()
    initial_selection = workspace.selected
    with pytest.raises(ReactiveConflictError), transaction():
        workspace.selected = 9
        preferences.theme = f"{preferences.theme}!"
        _write_from_elsewhere(preferences, "theme", "dark")
    assert workspace.selected == initial_selection


def test_a_computed_recomputes_when_another_owner_writes(follow: Follow, here: Member) -> None:
    workspace = Workspace()
    runs: list[int] = []

    class Detail(Component[DiscordTarget]):
        def __init__(self, workspace: Workspace) -> None:
            self.workspace = workspace

        @computed
        def title(self) -> str:
            runs.append(1)
            return f"build {self.workspace.selected}"

        @override
        def render(self):
            return Text(self.title)

    detail = Detail(workspace)
    assert detail.title == "build None"
    assert detail.title == "build None"
    assert len(runs) == 1
    workspace.selected = 7
    assert detail.title == "build 7"
    assert len(runs) == 2
