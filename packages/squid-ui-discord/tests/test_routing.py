"""Dispatch routed Discord controls without keeping a MessageRoot for their message.

A route format builds the control ID and decodes its parameters on a later interaction.
For example, `edit:build:{build_id:int}` maps `edit:build:5` to the integer argument 5.
Tests cover matching, handler registration, acknowledgement, and rendering these controls.
"""

from typing import cast, override

import anyio
import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord
import squid_ui.ext.discord.preview
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.primitives import Panel, RoutedButton, Row
from squid_ui.ext.discord.routing import Router
from squid_ui.ext.discord.testing import interaction_harness

EDIT_BUILD = sl.routing.Route("edit:build:{build_id:int}")
POLL_CLOSE = sl.routing.Route("poll:close")


class TestRouteFormats:
    def test_ids_and_matches_are_derived_from_one_format(self) -> None:
        assert EDIT_BUILD.params == ("build_id",)
        assert EDIT_BUILD.id(build_id=5) == "edit:build:5"
        assert EDIT_BUILD.match("edit:build:5") == {"build_id": 5}
        assert EDIT_BUILD.match("poll:close") is None

    def test_aliases_match_but_ids_remain_canonical(self) -> None:
        route = sl.routing.Route("r:builds:{build_id:int}:edit", aliases=("edit:build:{build_id:int}",))

        assert route.id(build_id=5) == "r:builds:5:edit"
        assert route.match("r:builds:5:edit") == {"build_id": 5}
        assert route.match("edit:build:5") == {"build_id": 5}

    def test_an_over_budget_id_is_a_layout_invariant_not_a_bad_argument(self) -> None:
        # Distinct from the cases above: the value is a fine `int`, Discord's limit is what
        # rejects it, so it fails as a layout invariant and not as a call error.
        with pytest.raises(LayoutInvariantError, match="over the 100"):
            EDIT_BUILD.id(build_id=10**200)


class TestRouter:
    async def test_dispatch_resolves_and_binds_installed_localization(self) -> None:
        class FakeClient:
            pass

        client = FakeClient()

        async def localize(_source) -> sl.text.Localization:
            return sl.text.Localization(locale="en-GB")

        runtime = squid_ui.ext.discord.install(
            cast(discord.Client, client), squid_ui.ext.discord.Config(localization=localize)
        )
        interaction = interaction_harness()
        interaction.client = client
        seen: list[str | None] = []
        router = Router()

        @router.route(POLL_CLOSE)
        async def close(source) -> None:
            del source
            seen.append(sl.text.current_localization().locale)

        await router.dispatch(interaction, POLL_CLOSE.id())
        await runtime.close()

        assert seen == ["en-GB"]

    async def test_a_select_handler_receives_values_then_route_parameters(self) -> None:
        seen: list[tuple[tuple[str, ...], int]] = []
        router = Router()

        @router.select(EDIT_BUILD)
        async def edit(_interaction, values: tuple[str, ...], build_id: int) -> None:
            seen.append((values, build_id))

        await router.dispatch(
            interaction_harness(),
            "edit:build:42",
            component=squid_ui.ext.discord.routing.RouteComponent.SELECT,
            values=("one", "two"),
        )  # type: ignore[arg-type]
        assert seen == [(("one", "two"), 42)]

    async def test_a_retired_namespaced_route_gets_a_friendly_response(self) -> None:
        seen: list[object] = []

        async def gone(interaction) -> None:
            seen.append(interaction)

        router = Router(namespace="r", on_gone=gone)
        interaction = interaction_harness()
        await router.dispatch(interaction, "r:retired:control")
        await router.dispatch(interaction_harness(), "other:control")

        assert seen == [interaction]

    @pytest.mark.parametrize("route", ["ctl:fixed:route", "{prefix}:fixed:route"])
    def test_routes_cannot_enter_the_message_root_namespace(self, route: str) -> None:
        with pytest.raises(ValueError, match="mount namespace"):
            Router().add(sl.routing.Route(route), _noop)

    async def test_a_failing_handler_reaches_the_error_hook(self) -> None:
        seen: list[str] = []

        async def hook(interaction, error, source: str) -> None:
            seen.append(source)

        router = Router(on_error=hook)

        @router.route(POLL_CLOSE)
        async def close(_interaction) -> None:
            raise RuntimeError("boom")

        await router.dispatch(interaction_harness(), "poll:close")
        assert seen == ["route:poll:close"]

    def test_shadowing_routes_are_rejected(self) -> None:
        router = Router()
        router.add(POLL_CLOSE, _noop)

        with pytest.raises(ValueError, match="overlaps"):
            router.add(sl.routing.Route("poll:{action}"), _noop)


class TestRouteGroups:
    async def test_child_groups_build_stable_routes_and_dispatch_them(self) -> None:
        root = squid_ui.ext.discord.routing.RouteGroup("r")
        polls = root.group("polls")
        close = polls.define("close", aliases=("poll:close",))
        seen: list[str] = []

        @polls.route(close)
        async def handle(_interaction) -> None:
            seen.append("close")

        router = Router(namespace=root, on_gone=_noop)
        await router.dispatch(interaction_harness(), close.id())
        await router.dispatch(interaction_harness(), "poll:close")

        assert close.id() == "r:polls:close"
        assert seen == ["close", "close"]
        assert router.template().fullmatch("r:polls:close")


class TestMiddleware:
    async def test_router_and_group_middleware_compose_outermost_first(self) -> None:
        seen: list[str] = []

        class Record(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            def __init__(self, name: str) -> None:
                self.name = name

            @override
            async def dispatch(self, request, proceed) -> None:
                seen.append(f"{self.name}:before")
                await proceed()
                seen.append(f"{self.name}:after")

        root = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        polls = root.group("polls")
        close = polls.define("close")
        router = Router(namespace=root, on_gone=_noop)
        router.add_middleware(Record("router"))
        root.add_middleware(Record("root"))
        polls.add_middleware(Record("polls"))

        @polls.route(close)
        async def handle(_interaction) -> None:
            seen.append("handler")

        await router.dispatch(interaction_harness(), close.id())

        assert seen == [
            "router:before",
            "root:before",
            "polls:before",
            "handler",
            "polls:after",
            "root:after",
            "router:after",
        ]

    async def test_returning_without_calling_next_short_circuits_and_still_acknowledges(self) -> None:
        seen: list[str] = []

        class Stop(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                seen.append("stopped")

        interaction = interaction_harness()
        router = Router()
        router.add_middleware(Stop())

        @router.route(POLL_CLOSE)
        async def handle(_interaction) -> None:
            seen.append("handler")

        await router.dispatch(interaction, POLL_CLOSE.id())

        assert seen == ["stopped"]
        interaction.response.defer.assert_awaited_once_with()


class TestAcknowledgement:
    async def test_a_slow_handler_is_acknowledged_while_it_keeps_running(self) -> None:
        interaction = interaction_harness()
        finished = False
        router = Router(acknowledgement_timeout=0.01)

        @router.route(POLL_CLOSE)
        async def slow(_interaction) -> None:
            nonlocal finished
            await anyio.sleep(0.03)
            finished = True

        await router.dispatch(interaction, POLL_CLOSE.id())

        assert finished
        interaction.response.defer.assert_awaited_once_with()

    async def test_a_modal_response_is_not_overwritten(self) -> None:
        interaction = interaction_harness()
        router = Router()

        @router.route(POLL_CLOSE)
        async def respond(current) -> None:
            await current.response.send_modal(object())

        await router.dispatch(interaction, POLL_CLOSE.id())

        interaction.response.send_modal.assert_awaited_once()
        interaction.response.defer.assert_not_awaited()


class TestDrawing:
    def test_a_routed_button_places_exactly_where_a_primitive_asks(self) -> None:
        document = Panel((Row((RoutedButton("Edit", EDIT_BUILD.id(build_id=3)),)),))

        view = sd.static_view([document])
        buttons = [child for child in view.walk_children() if isinstance(child, discord.ui.Button)]

        assert [button.custom_id for button in buttons] == ["edit:build:3"]


class _FakeClient:
    """Weak-referenceable stand-in recording what `register` installs."""

    def __init__(self) -> None:
        self.items: list[type] = []

    def add_dynamic_items(self, *items: type) -> None:
        self.items.extend(items)


class TestClientRegistration:
    def test_a_second_router_with_an_overlapping_route_is_rejected(self) -> None:
        client = _FakeClient()
        first, second = Router(), Router()
        first.add(sl.routing.Route("poll:{action}"), _noop)
        second.add(POLL_CLOSE, _noop)
        first.register(client)  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="overlaps"):
            second.register(client)  # type: ignore[arg-type]
        assert len(client.items) == 1


async def _noop(_interaction) -> None: ...


class TestRouteHandles:
    async def test_rejected_reload_leaves_imported_handle_and_dispatch_unchanged(self) -> None:
        group = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        seen: list[int] = []

        @group.route("edit:{build_id:int}", aliases=("old:{build_id:int}",))
        async def edit(interaction: discord.Interaction[discord.Client], build_id: int) -> None:
            seen.append(build_id)

        router = Router(namespace=group, on_gone=_noop)
        router.register(_FakeClient())  # type: ignore[arg-type]
        identity = edit.route

        async def invalid(interaction: discord.Interaction[discord.Client], typo: int) -> None:
            pytest.fail("invalid handler was installed")

        with pytest.raises(ValueError, match="asks for"):
            group.route("edit:{build_id:int}", aliases=("old:{build_id:int}",))(invalid)
        with pytest.raises(ValueError, match="changed aliases"):
            group.route("edit:{build_id:int}")
        with pytest.raises(RuntimeError, match="must be defined before"):
            group.route("new")

        assert edit.route is identity
        await edit(interaction_harness(), 4)
        await router.dispatch(interaction_harness(), "old:5")
        assert seen == [4, 5]
