"""Public namespace and packaging contracts for the portable engine."""

from importlib import import_module
from types import ModuleType

import pytest

import squid_reactivity
import squid_ui as sl
from squid_reactivity.resources import resource
from squid_ui import testing

# Public namespace policy: docs/plans/completed/squid-layouts-redesign/58-public-api-narrowing.md.
# Importing these modules must not replace a public factory with a module object.

ROOT_NAMESPACES = (
    "chrome",
    "document",
    "emoji",
    "entity",
    "errors",
    "forms",
    "guards",
    "interactions",
    "operations",
    "palette",
    "planning",
    "profiling",
    "routing",
    "resources",
    "runtime",
    "scene",
    "semantic",
    "sources",
    "temporal",
    "text",
)


@pytest.mark.parametrize(
    ("package", "names"),
    (
        ("authoring", ("document", "semantic", "presentations", "grids", "rosters")),
        ("content", ("assets", "emoji", "entity", "temporal", "text")),
        ("interactions", ("forms", "guards", "ownership")),
    ),
)
def test_grouped_modules_preserve_root_shortcuts(package: str, names: tuple[str, ...]) -> None:
    for name in names:
        assert getattr(sl, name) is import_module(f"squid_ui.{package}.{name}")
    assert callable(sl.handlers)


def test_namespaces_are_modules_not_shadowed_callables() -> None:
    """`import squid_ui.content.entity as e` must not hand back a factory."""
    for name in ROOT_NAMESPACES:
        assert isinstance(getattr(sl, name), ModuleType), f"sl.{name} is shadowed"


def test_promoted_value_modules_do_not_shadow_their_factories() -> None:
    """Importing authored collections preserves the matching factories."""
    import_module("squid_ui.authoring.grids")
    import_module("squid_ui.authoring.rosters")
    import_module("squid_ui.factories.collections")

    assert callable(sl.grid) and callable(sl.roster) and callable(sl.tally)


def test_reactivity_shortcuts_are_for_component_authoring() -> None:
    assert sl.state is squid_reactivity.state
    assert sl.computed is squid_reactivity.computed
    assert sl.resource is resource
    assert not hasattr(sl.runtime, "transaction")
    assert not hasattr(sl.runtime, "Topic")
    assert not hasattr(sl.runtime, "ReactiveWriteError")


def test_engine_imports_without_transport_or_store_dependencies() -> None:
    """Core imports must work without optional execution, frontend, widget, or storage packages."""
    testing.assert_imports_without(
        [
            "squid_ui",
            "squid_ui.planning",
            "squid_ui.routing",
            "squid_ui.profiling",
            "squid_ui.runtime",
            "squid_reactivity",
            "squid_reactivity.topics",
        ],
        "discord",
        "anyio",
        "squid_storage",
        "squid_ui.ext.discord",
        "squid_ui.ext.slack",
        "squid_ui.ext.html",
        "squid_ui_widgets",
    )
