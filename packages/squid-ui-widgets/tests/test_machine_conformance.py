"""Shared transition and render contracts for the machines in MACHINES.

Add each new state-machine widget to the catalogue to apply these checks.
"""

from collections.abc import Callable
from typing import Any

import pytest

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui import testing as engine
from squid_ui.authoring.semantic import (
    Action,
    Choices,
    FormTrigger,
    RoutedAction,
    RoutedChoices,
)
from squid_ui.ext.discord.target import DISCORD_V2_DPY27
from squid_ui_widgets import testing as wt

KEYED_CONTROLS = (Action, Choices, FormTrigger, RoutedAction, RoutedChoices)
# The catalogue intentionally erases unrelated state and target parameters so every
# advertised machine can share the same behavioral-law parametrization.
type ConformanceMachine = widgets.StateMachine[Any, Any]
type MachineFactory = Callable[[], ConformanceMachine]


def _form(title: str = "Value") -> ui.forms.FormSpec:
    return ui.forms.FormSpec(title, (ui.forms.TextField(key="value", label="Value"),))


def _decision() -> widgets.Decision:
    return widgets.Decision("Choose", (widgets.DecisionOption("one", "One"), widgets.DecisionOption("two", "Two")))


def _collection() -> widgets.CollectionEditor:
    return widgets.CollectionEditor("Items", create=_form(), label=lambda value: str(value["value"]))


def _editor() -> widgets.Editor:
    return widgets.Editor("Edit", (widgets.EditorSection.from_form("value", "Value", _form()),))


def _menu() -> widgets.Menu:
    return widgets.Menu("Menu", (widgets.MenuEntry("entry", "Entry", "Body"),))


def _tabs() -> widgets.machines.Tabs:
    return widgets.machines.Tabs((widgets.Tab("one", "One", "Body"), widgets.Tab("two", "Two", "Other")), key="tabs")


def _multi_choice() -> widgets.MultiChoice:
    return widgets.MultiChoice(
        "Choices",
        (
            widgets.MultiChoiceGroup(
                "group", "Group", (ui.semantic.Choice("one", "One"), ui.semantic.Choice("two", "Two"))
            ),
        ),
    )


def _ranked() -> widgets.RankedList:
    return widgets.RankedList(("A", "B", "C"), key="ranked", label=str, value=len, page_size=2)


def _wizard() -> widgets.machines.Wizard:
    return widgets.machines.Wizard("Wizard", (widgets.WizardStep("value", "Value", _form()),), review=True)


MACHINES: tuple[tuple[str, MachineFactory], ...] = (
    ("decision", _decision),
    ("collection", _collection),
    ("editor", _editor),
    ("menu", _menu),
    ("tabs", _tabs),
    ("multi_choice", _multi_choice),
    ("ranked", _ranked),
    ("wizard", _wizard),
)

machine = pytest.mark.parametrize("build", [build for _name, build in MACHINES], ids=[name for name, _ in MACHINES])


def _control_keys(nodes: tuple[object, ...]) -> list[str]:
    return [node.key for node in engine.walk(nodes) if isinstance(node, KEYED_CONTROLS)]


@machine
def test_each_shell_renders_nonempty_nodes_with_unique_control_keys(build: MachineFactory) -> None:
    """Duplicate semantic keys make control identity ambiguous."""
    for nodes in (wt.mounted(build()).nodes, wt.routed(build(), target=DISCORD_V2_DPY27).nodes):
        assert nodes
        keys = _control_keys(nodes)

        duplicates = {key for key in keys if keys.count(key) > 1}

        assert not duplicates, f"{sorted(duplicates)} appear more than once in one render"
