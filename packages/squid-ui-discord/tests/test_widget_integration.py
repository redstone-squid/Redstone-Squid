"""Widget integration with Discord planning and mounted control keys.

The widget package tests state transitions independently. This shared table checks
mounted handler keys and dispatches a usable authored key through the message root.
"""

from collections.abc import Callable

import pytest

import squid_ui as sl
import squid_ui_widgets as sp
from squid_ui import testing as engine
from squid_ui.authoring.adaptations import Paged
from squid_ui.authoring.semantic import Action, Choices, FormTrigger, List
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.ext.discord.testing import commit_render, interaction_harness
from squid_ui.planning.pagination.materialized import (
    MATERIALIZED_NEXT_KEY,
)
from squid_ui.profiling import ActionStatus, MemoryProfiler, OperationKind

KEYED_CONTROLS = (Action, Choices, FormTrigger)


def _form() -> sl.forms.FormSpec:
    return sl.forms.FormSpec("Value", (sl.forms.TextField(key="value", label="Value"),))


def _decision() -> sl.Component[DiscordTarget]:
    return sp.Decision("Choose", (sp.DecisionOption("one", "One"), sp.DecisionOption("two", "Two"))).build_component()


def _collection() -> sl.Component[DiscordTarget]:
    return sp.CollectionEditor("Items", create=_form(), label=lambda value: str(value["value"])).build_component()


def _editor() -> sl.Component[DiscordTarget]:
    return sp.Editor("Edit", (sp.EditorSection.from_form("value", "Value", _form()),)).build_component()


def _menu() -> sl.Component[DiscordTarget]:
    return sp.Menu("Menu", (sp.MenuEntry("entry", "Entry", "Body"),)).build_component()


def _tabs() -> sl.Component[DiscordTarget]:
    return sp.Tabs((sp.Tab("one", "One", "Body"), sp.Tab("two", "Two", "Other")), key="tabs")


def _multi_choice() -> sl.Component[DiscordTarget]:
    return sp.MultiChoice(
        "Choices",
        (sp.MultiChoiceGroup("group", "Group", (sl.semantic.Choice("one", "One"), sl.semantic.Choice("two", "Two"))),),
    ).build_component()


def _ranked() -> sl.Component[DiscordTarget]:
    return sp.RankedList(("A", "B", "C"), key="ranked", label=str, value=len, page_size=2).build_component()


def _wizard() -> sl.Component[DiscordTarget]:
    return sp.Wizard("Wizard", (sp.WizardStep("value", "Value", _form()),), review=True)


def _agreement() -> sl.Component[DiscordTarget]:
    return sp.Agreement("Approve?", (sp.AgreementParticipant("1", "One"),))


WIDGETS: tuple[tuple[str, Callable[[], sl.Component[DiscordTarget]]], ...] = (
    ("decision", _decision),
    ("collection", _collection),
    ("editor", _editor),
    ("menu", _menu),
    ("tabs", _tabs),
    ("multi_choice", _multi_choice),
    ("ranked", _ranked),
    ("wizard", _wizard),
    ("agreement", _agreement),
)


def _pagers(tree: tuple[sl.semantic.AnyLayoutNode, ...]) -> list[Paged | List]:
    return [node for node in engine.walk(tree) if isinstance(node, Paged | List)]


widget = pytest.mark.parametrize("build", [build for _name, build in WIDGETS], ids=[name for name, _ in WIDGETS])


@widget
async def test_one_interaction_through_the_real_funnel_reaches_a_handler(
    build: Callable[[], sl.Component[DiscordTarget]],
) -> None:
    """Dispatch a usable authored key and require successful handler execution.

    Choose from the controls that were registered for this render, skipping disabled
    actions and supplying one value for a picker. This calls message-root dispatch directly;
    it does not exercise Discord custom-ID decoding or assert a widget state change.
    """
    component = build()
    profiler = MemoryProfiler()
    message_root = MessageRoot(component, access=Everyone(), timeout=None, profiler=profiler)
    commit_render(message_root)
    handlers = set(message_root.snapshot().handler_keys)

    key: str | None = None
    values: list[str] | None = None
    tree = engine.render_tree(component)
    for node in engine.walk(tree):
        if not isinstance(node, KEYED_CONTROLS) or node.key not in handlers:
            continue
        if isinstance(node, Action) and not node.available:
            continue
        key = node.key
        if isinstance(node, Choices):
            values = [node.choices[0].key]
        break
    if key is None:
        # A widget that pages through the planner draws no keyed control of its own.
        key = next((f"{MATERIALIZED_NEXT_KEY}.{pager.key}" for pager in _pagers(tree)), None)

    assert key is not None, "every advertised widget draws at least one usable control"

    interaction = interaction_harness()
    # Values only when there are some: `dispatch(key, interaction, ())` is a *selection* of
    # nothing, and a button pressed that way never reaches its press handler.
    if values is None:
        await message_root.dispatch(key, interaction)
    else:
        await message_root.dispatch(key, interaction, values)

    assert interaction.response.is_done()
    trace = next(trace for trace in profiler.snapshot().recent if trace.operation is OperationKind.DISPATCH)
    assert trace.result.dispatch is not None
    assert trace.result.dispatch.action is ActionStatus.HANDLED, f"{key!r} did not complete a handler"
