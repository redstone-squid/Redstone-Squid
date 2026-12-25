"""Routed pagination through layout, scene serialization, and Discord drawing."""

from typing import cast

import discord
import pytest

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui import scene, testing
from squid_ui.ext.discord import DISCORD_V1_DPY27, DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.modal import build_form_modal
from squid_ui.ext.discord.primitives import Lines
from squid_ui.ext.discord.rendering import render_message
from squid_ui.ext.discord.routing import Router
from squid_ui.ext.discord.testing import interaction_harness, query
from squid_ui.pages import RoutedPage
from squid_ui.planning import Target, plan
from squid_ui.planning.pagination.navigation import page_jump_form, page_jump_nav, page_select_nav
from squid_ui.routing import RouteRef
from squid_ui.selectors import select as select_node
from squid_ui_widgets import testing as wt


@pytest.mark.parametrize("target", [DISCORD_V1_DPY27, DISCORD_V2_DPY27])
async def test_routed_jump_button_opens_form_after_router_recreation(target: Target) -> None:
    jump = ui.routing.Route("page:jump:{page:int}:{pages:int}")
    result = plan(
        Lines(tuple(f"Entry {index}" for index in range(100))).paged(
            key="rows",
            page_size=1,
            page=RoutedPage(
                2,
                lambda page: RouteRef(f"page:{page}"),
                jump_route=lambda page, pages: jump.bind(page=page, pages=pages),
            ),
        ),
        target=target,
        nav=page_jump_nav,
    )
    restored = scene.Codec.loads(scene.Codec.dumps(result.scene))
    button = testing.find_all(restored, discord_scene.RoutedButton)[1]
    assert button.route_id == jump.id(page=2, pages=100)
    assert not result.bindings and not result.form_bindings

    # A fresh host registers its route without retaining anything from planning.
    router = Router()
    seen: list[int] = []

    @router.route(jump)
    async def open_form(interaction: discord.Interaction, page: int, pages: int) -> None:
        spec = page_jump_form(page, pages)

        async def submit(current: discord.Interaction, values: dict[str, object]) -> None:
            parsed = await spec.evaluate(values)
            assert not parsed.errors
            seen.append(cast(int, parsed.values["page"]) - 1)
            await current.response.defer()

        await interaction.response.send_modal(build_form_modal(spec, on_submit=submit))

    interaction = interaction_harness()
    await router.dispatch(interaction, button.route_id)
    modal = interaction.response.send_modal.await_args.args[0]
    field = modal.children[0].component
    assert field.default == "3"
    field._value = "73"
    await modal.on_submit(interaction_harness())
    assert seen == [72]


async def test_routed_widget_encodes_resolved_form_range_and_uses_existing_transition() -> None:
    # Text pressure creates more pages than the requested four entries per page.
    machine = widgets.RankedList(tuple("x" * 1500 for _ in range(8)), key="ranked", label=str, value=len, page_size=4)
    encoded: dict[str, tuple[widgets.TransitionRoute[widgets.RankedListState], int, int]] = {}

    def jump(route: widgets.TransitionRoute[widgets.RankedListState], page: int, pages: int) -> RouteRef:
        key = f"ranking:jump:{route.state.page}:{page}:{pages}"
        encoded[key] = route, page, pages
        return RouteRef(key)

    driver = widgets.RouteDriver[widgets.RankedListState](
        lambda route: RouteRef(f"ranking:{route.phase}:{route.state.page}"),
        jump_route=jump,
    )
    result = plan(driver.render(machine, machine.initial_state), target=DISCORD_V2_DPY27, nav=page_jump_nav)
    button = testing.find_all(result.scene, discord_scene.RoutedButton)[1]
    route, page, pages = encoded[button.route_id]
    assert result.scene.pagers[0].pages is not None
    assert pages == result.scene.pagers[0].pages and pages > 2
    form = page_jump_form(page, pages)
    submitted = await form.evaluate({"page": str(pages)})
    assert not submitted.errors
    restored = widgets.RouteDriver[widgets.RankedListState](lambda _route: RouteRef("unused"))
    state = restored.transition(
        machine, route.state, route.action, values=(str(cast(int, submitted.values["page"]) - 1),)
    )
    assert state.page == pages - 1


def test_discord_draws_persistent_buttons_and_jump_options() -> None:
    rendered = render_message(
        Lines(("one", "two", "three")).paged(
            key="rows",
            page_size=1,
            page=RoutedPage(1, lambda value: RouteRef(f"page:{value}"), lambda: RouteRef("page:seek")),
        ),
        nav=page_select_nav,
    )
    buttons = [item for item in rendered.view.walk_children() if isinstance(item, discord.ui.Button)]
    select = query(rendered.view, select_node(discord.ui.Select)).all()[0].node
    assert [button.custom_id for button in buttons] == ["page:0", "page:2"]
    assert select.custom_id == "page:seek"
    assert [option.value for option in select.options if option.default] == ["1"]
    assert not rendered.plan.bindings


def test_routed_multi_choice_draws_selected_defaults_and_clears_only_its_window() -> None:
    machine = widgets.MultiChoice(
        "Roles",
        (widgets.MultiChoiceGroup("roles", "Roles", tuple(ui.choice(str(i), key=str(i)) for i in range(30))),),
        committed=("0", "25"),
        maximum=4,
    )
    state = machine.transition(machine.initial_state, "page:roles:next")
    rendered = wt.routed(machine, state, target=DISCORD_V2_DPY27)
    assert rendered.planned is not None
    picker = testing.find(rendered.planned.scene, discord_scene.RoutedSelect)
    assert [option.value for option in picker.options if option.default] == ["25"]
    route = next(route for route in rendered.routes if route.phase == "input")
    cleared = machine.transition(route.state, route.action, values=())
    assert cleared.staged == ("0",)
    assert cleared.committed == ("0", "25")
