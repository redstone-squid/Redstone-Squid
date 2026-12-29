"""State values: what a cell will hold, and when its version moves."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, override

import pytest

from squid_reactivity.diagnostics import CellReport, inspect_model
from squid_ui import Component, state
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import DiscordTarget


@dataclass(frozen=True, slots=True)
class Filters:
    limit: int = 10


class Service:
    """Opaque collaborator used to distinguish identity tracking from ordinary value comparison."""


def cell_of(component: Component[Any, Any], name: str) -> CellReport:
    return inspect_model(component).cells[name]


class Panel(Component[DiscordTarget]):
    service: Service
    rows: Sequence[str] = state([], persist=True)
    channels: Mapping[str, int | None] = state({"log": None}, persist=True)
    filters: Filters = state(Filters(), persist=True)

    @override
    def render(self):
        return Text(str(self.rows))


class TestReplacement:
    def test_a_builtin_container_is_stored_as_assigned(self):
        """Read-only annotations guide callers; assigning a container does not copy or freeze it."""
        panel = Panel(Service())
        rows = ["a"]
        panel.rows = rows
        assert panel.rows is rows

    def test_a_default_is_shared_rather_than_copied(self):
        first, second = Panel(Service()), Panel(Service())
        assert first.channels is second.channels

    def test_a_replacement_is_a_write(self):
        panel = Panel(Service())
        before = cell_of(panel, "channels").version
        panel.channels = {**panel.channels, "log": 1}
        assert panel.channels == {"log": 1}
        assert cell_of(panel, "channels").version == before + 1


class TestMutated:
    def test_it_moves_the_version_of_the_field_holding_the_object(self):
        panel = Panel(Service())
        before = cell_of(panel, "service").version
        panel.mutated(panel.service)
        assert cell_of(panel, "service").version == before + 1

    def test_a_replaced_value_is_not_a_collaborator(self):
        """A plain container is replaced, never mutated; identity would find it, so refuse it."""
        panel = Panel(Service())
        with pytest.raises(TypeError, match="no opaque state"):
            panel.mutated(panel.channels)

    def test_an_object_held_twice_must_be_named(self):
        class Twice(Component[DiscordTarget]):
            service: Service
            first: Service = state(opaque=True)
            second: Service = state(opaque=True)

            @override
            def setup(self) -> None:
                self.first = self.second = self.service

            @override
            def render(self):
                return Text("")

        shared = Service()
        with pytest.raises(TypeError, match="more than one field"):
            Twice(shared).mutated(shared)


class TestOpaqueFields:
    def test_they_hold_a_collaborator(self):
        service = Service()
        panel = Panel(service)
        assert panel.service is service

    def test_they_are_left_out_of_exported_state(self):
        from squid_reactivity import export_state

        assert set(export_state(Panel(Service()))) == {"rows", "channels", "filters"}

    def test_they_cannot_be_persisted_on_request(self):
        with pytest.raises(TypeError, match="not serializable"):
            state(opaque=True, persist=True)

    def test_they_settle_on_identity_rather_than_equality(self):
        """`==` on a collaborator is the author's code, not a cheap settled-value check."""

        class Loud(Service):
            @override
            def __eq__(self, other: object) -> bool:
                message = "a collaborator was compared"
                raise AssertionError(message)

            __hash__ = None  # type: ignore[bad-assignment]

        class Holder(Component[DiscordTarget]):
            service: Service | None = state(None, opaque=True)

            @override
            def render(self):
                return Text("")

        holder = Holder()
        replacement = Loud()
        holder.service = Loud()
        holder.service = replacement
        assert holder.service is replacement


class TestVersions:
    def test_a_write_moves_the_version(self):
        panel = Panel(Service())
        before = cell_of(panel, "rows").version
        panel.rows = ("a",)
        assert cell_of(panel, "rows").version == before + 1

    def test_a_write_that_changes_nothing_does_not(self):
        panel = Panel(Service())
        panel.rows = ("a",)
        settled = cell_of(panel, "rows").version
        panel.rows = ("a",)
        assert cell_of(panel, "rows").version == settled

    def test_reading_a_default_is_not_a_write(self):
        panel = Panel(Service())
        assert panel.filters == Filters()
        assert cell_of(panel, "filters").version == 0
