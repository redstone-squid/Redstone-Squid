"""Matrix tables and exact or adaptive selectable grids."""

from typing import cast, override

import pytest

import squid_ui as sl
import squid_ui.ext.discord
import squid_ui_widgets as sp
from squid_ui.errors import UnsolvableLayoutError
from squid_ui.ext.discord import primitives
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.planning.allocation import AllocationSnapshot
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.composition_search import CompositionInfeasibleError
from squid_ui.runtime import PresentationState
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import query, select
from tests.support.planning import retained_allocation


def _cells(count: int) -> tuple[sp.GridCell, ...]:
    return tuple(sp.GridCell(f"cell-{index}", f"Cell {index}") for index in range(count))


async def _pick(_event: sl.SelectionEvent) -> None: ...


def test_explicit_matrix_table_is_dense_and_authoritative() -> None:
    table = sl.table(
        sl.columns(sl.column("Name"), sl.column("Value")),
        sl.table_row("Alpha", "1"),
        sl.table_row("Beta", "2"),
        key="stats",
        display=sl.semantic.TableDisplay.MATRIX,
    )

    result = sl.planning.plan(table, target=squid_ui.ext.discord.DISCORD_V2_DPY27)
    text = query(result.scene, select(discord_scene.Text)).all()[0].node.content

    assert text.splitlines()[1].split() == ["Name", "Value"]
    assert "-+-" not in text
    assert isinstance(retained_allocation(result), AllocationSnapshot)
    assert any(selection == "matrix" for _, selection in result.report.selected_offers)


async def test_exact_button_grid_keeps_rows_keys_disabled_state_and_payload() -> None:
    seen: list[sl.SelectionEvent] = []

    async def pick(event: sl.SelectionEvent) -> None:
        seen.append(event)

    cells = (*_cells(6)[:5], sp.GridCell("blocked", "Blocked", available=False))
    result = sl.planning.plan(
        squid_ui.ext.discord.button_grid(*cells, key="board", columns=5, on_pick=pick),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
    )
    rows = [match.node for match in query(result.scene, select(discord_scene.Row)).all()]
    buttons = [match.node for match in query(result.scene, select(discord_scene.Button)).all()]

    assert [len(row.items) for row in rows] == [5, 1]
    assert buttons[-1].disabled
    await result.bindings[buttons[0].action].handler(
        sl.PressEvent(sl.interactions.Actor("7"), cast(sl.interactions.ActionResponder, object()), context=None)
    )
    assert seen[0].values == ("cell-0",)


def test_exact_button_grid_refuses_illegal_discord_shapes_in_planning() -> None:
    with pytest.raises(CompositionInfeasibleError):
        sl.planning.plan(
            squid_ui.ext.discord.button_grid(*_cells(6), key="wide", columns=6, on_pick=_pick),
            target=squid_ui.ext.discord.DISCORD_V2_DPY27,
        )
    with pytest.raises(UnsolvableLayoutError):
        sl.planning.plan(
            squid_ui.ext.discord.button_grid(*_cells(35), key="large", columns=5, on_pick=_pick),
            target=squid_ui.ext.discord.DISCORD_V2_DPY27,
        )


@pytest.mark.parametrize(
    ("count", "columns", "scene_type", "strategy"),
    [
        (5, 5, discord_scene.Button, "buttons"),
        (6, 6, discord_scene.Select, "coordinate"),
        (30, 6, discord_scene.Select, "paged_select"),
    ],
)
def test_semantic_grid_selects_a_legal_strategy(count: int, columns: int, scene_type: type, strategy: str) -> None:
    result = sl.planning.plan(
        sl.grid(*_cells(count), key="board", columns=columns, on_pick=_pick),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
    )

    assert query(result.scene, select(scene_type)).exists()
    assert result.certificate is CertificateScope.FAMILY
    if strategy == "paged_select":
        picker = query(result.scene, select(discord_scene.Select)).all()[0].node
        assert 1 <= len(picker.options) <= 25
        assert result.scene.pagers[0].pages == 2


def test_changed_grid_shape_recomputes_its_shared_representation() -> None:
    session = PresentationState()
    first = sl.planning.plan(
        sl.grid(*_cells(6), key="board", columns=6, on_pick=_pick),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
        session=session,
    )
    session.apply_updates(first.session_updates)

    second = sl.planning.plan(
        sl.grid(*_cells(5), key="board", columns=5, on_pick=_pick),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
        session=session,
    )

    assert query(second.scene, "scene.Button").exists()
    assert retained_allocation(second) is not retained_allocation(first)


async def test_coordinate_grid_lists_only_available_cells_and_submits_stable_keys() -> None:
    seen: list[sl.SelectionEvent] = []

    async def pick(event: sl.SelectionEvent) -> None:
        seen.append(event)

    result = sl.planning.plan(
        sl.grid(
            sp.GridCell("open", "Open"),
            sp.GridCell("blocked", "Blocked", available=False),
            key="board",
            columns=6,
            on_pick=pick,
        ),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
    )
    picker = query(result.scene, select(discord_scene.Select)).all()[0].node

    assert [(option.label, option.value) for option in picker.options] == [("A1 — Open", "open")]
    await result.bindings[picker.action].handler(
        sl.SelectionEvent(
            sl.interactions.Actor("7"), cast(sl.interactions.ActionResponder, object()), values=("open",), context=None
        )
    )
    assert seen[0].values == ("open",)


def test_grid_authoring_rejects_empty_duplicate_and_nonpositive_shapes() -> None:
    with pytest.raises(ValueError, match="at least one cell"):
        sl.grid(key="board", columns=1, on_pick=_pick)
    with pytest.raises(ValueError, match="unique"):
        sl.grid(*_cells(1), *_cells(1), key="board", columns=1, on_pick=_pick)
    with pytest.raises(ValueError, match="positive"):
        squid_ui.ext.discord.button_grid(*_cells(1), key="board", columns=0, on_pick=_pick)
    with pytest.raises(ValueError, match="key must not be empty"):
        squid_ui.ext.discord.button_grid(*_cells(1), key="", columns=1, on_pick=_pick)


def test_semantic_grid_namespaces_its_key_inside_a_component_boundary() -> None:
    class Child(sl.Component[ComponentsV2Target]):
        @override
        def render(self):
            return sl.grid(*_cells(2), key="board", columns=2, on_pick=_pick)

    class Parent(sl.Component[ComponentsV2Target]):
        def __init__(self) -> None:
            self.child = Child()

        @override
        def render(self):
            return self.child.keyed("child")

    tree = render_component_tree(Parent())
    placement = tree.nodes[0]
    assert isinstance(placement, sl.semantic.ComponentPlacement)
    grid = cast(sl.semantic.Grid, placement.children[0])

    assert grid.key == "child.board"


@pytest.mark.parametrize("base", list(sl.Tone))
def test_exact_grid_custom_roles_use_the_base_button_style(base: sl.Tone) -> None:
    def document(tone: sl.Tone | sl.Role) -> tuple[primitives.Row, ...]:
        return squid_ui.ext.discord.button_grid(
            sp.GridCell("pick", "Pick", tone=tone), key="grid", columns=1, on_pick=_pick
        )

    builtin = sl.planning.plan(document(base), target=squid_ui.ext.discord.DISCORD_V2_DPY27)
    custom = sl.planning.plan(document(sl.Role("app.custom", base)), target=squid_ui.ext.discord.DISCORD_V2_DPY27)
    assert custom.scene == builtin.scene
