"""Public namespace and packaging contracts for the machine library."""

import squid_ui_widgets as widgets
from squid_ui import testing as engine


def test_the_confirm_guard_composes_with_portable_guards() -> None:
    import squid_ui as ui

    assert ui.guards.all_of(ui.guards.cooldown(5), widgets.guards.confirm("Sure?"))


def test_patterns_import_without_a_transport_installed() -> None:
    """Block frontend and host imports to expose accidental package dependencies."""
    engine.assert_imports_without(
        [
            "squid_ui_widgets",
            "squid_ui_widgets.guards",
            "squid_ui_widgets.machines",
        ],
        "discord",
        "anyio",
        "squid_storage",
        "squid_ui.ext.discord",
    )


def test_component_and_machine_entrypoints_are_distinct() -> None:
    import squid_ui as ui

    for component, machine in ((widgets.Tabs, widgets.machines.Tabs), (widgets.Wizard, widgets.machines.Wizard)):
        assert issubclass(component, ui.Component)
        assert not issubclass(machine, ui.Component)
        assert not hasattr(component, "build_component")
        assert not hasattr(machine, "build_component")
