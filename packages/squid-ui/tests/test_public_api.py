"""Public namespace and packaging contracts for the portable engine."""

from importlib import import_module
from types import ModuleType

import pytest

import squid_reactivity
import squid_ui as ui
from squid_reactivity.resources import resource
from squid_ui import testing

# Public namespace policy: docs/plans/completed/squid-layouts-redesign/58-public-api-narrowing.md.
# Importing these modules must not replace a public factory with a module object.

ROOT_NAMESPACES = (
    "chrome",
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
        ("authoring", ("semantic", "presentations")),
        ("content", ("assets", "emoji", "entity", "temporal", "text")),
        ("interactions", ("forms", "guards", "ownership")),
    ),
)
def test_grouped_modules_preserve_root_shortcuts(package: str, names: tuple[str, ...]) -> None:
    for name in names:
        assert getattr(ui, name) is import_module(f"squid_ui.{package}.{name}")
    assert callable(ui.handlers)


def test_namespaces_are_modules_not_shadowed_callables() -> None:
    """`import squid_ui.content.entity as e` must not hand back a factory."""
    for name in ROOT_NAMESPACES:
        assert isinstance(getattr(ui, name), ModuleType), f"ui.{name} is shadowed"


def test_reactivity_shortcuts_are_for_component_authoring() -> None:
    assert ui.state is squid_reactivity.state
    assert ui.computed is squid_reactivity.computed
    assert ui.resource is resource
    assert not hasattr(ui.runtime, "transaction")
    assert not hasattr(ui.runtime, "Topic")
    assert not hasattr(ui.runtime, "ReactiveWriteError")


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
