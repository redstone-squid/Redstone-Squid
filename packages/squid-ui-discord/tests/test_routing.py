"""Dispatch routed Discord controls without keeping a MessageRoot for their message.

A route format builds the control ID and decodes its parameters on a later interaction.
For example, `edit:build:{build_id:int}` maps `edit:build:5` to the integer argument 5.
Tests cover matching, handler registration, acknowledgement, and rendering these controls.
"""

from datetime import timedelta
from typing import Any, cast, override

import anyio
import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord
import squid_ui.ext.discord.preview
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.primitives import Option, Panel, RoutedButton, RoutedSelect, Row
from squid_ui.ext.discord.rendering import render_static
from squid_ui.ext.discord.routing import Router
from squid_ui.ext.discord.routing._client import _dispatch_item
from squid_ui.ext.discord.testing import interaction_harness, query
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.profiling import MemoryProfiler, OperationKind, TraceStatus
from squid_ui.profiling.profiler import _MAX_NAME_LENGTH
from squid_ui.selectors import select as select_node

EDIT_BUILD = sl.routing.Route("edit:build:{build_id:int}")
POLL_CLOSE = sl.routing.Route("poll:close")
NAME_BUILD = sl.routing.Route("name:build:{slug}")


class TestRouteFormats:
    def test_ids_and_matches_are_derived_from_one_format(self) -> None:
        assert EDIT_BUILD.params == ("build_id",)
        assert EDIT_BUILD.id(build_id=5) == "edit:build:5"
        assert EDIT_BUILD.match("edit:build:5") == {"build_id": 5}
        assert EDIT_BUILD.match("poll:close") is None

    def test_a_route_with_no_parameters_is_its_own_id(self) -> None:
        assert POLL_CLOSE.id() == "poll:close"
        assert POLL_CLOSE.match("poll:close") == {}

    def test_aliases_match_but_ids_remain_canonical(self) -> None:
        route = sl.routing.Route("r:builds:{build_id:int}:edit", aliases=("edit:build:{build_id:int}",))

        assert route.id(build_id=5) == "r:builds:5:edit"
        assert route.match("r:builds:5:edit") == {"build_id": 5}
        assert route.match("edit:build:5") == {"build_id": 5}

    @pytest.mark.parametrize(
        "alias",
        ["edit:build:{id:int}", "edit:build:{build_id}", "edit:build:{build_id}:{extra}"],
    )
    def test_aliases_keep_the_canonical_parameter_contract(self, alias: str) -> None:
        with pytest.raises(ValueError, match="same parameters and converters"):
            sl.routing.Route("r:builds:{build_id:int}:edit", aliases=(alias,))

    def test_aliases_with_an_internal_overlap_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="could decode through both"):
            sl.routing.Route("r:{value}:fixed", aliases=("r:fixed:{value}",))

    def test_a_converter_narrows_the_pattern_and_types_the_value(self) -> None:
        # Reject a non-numeric ID during matching, before an integer handler receives it.
        assert EDIT_BUILD.match("edit:build:abc") is None
        assert NAME_BUILD.match("name:build:abc") == {"slug": "abc"}
        assert isinstance(EDIT_BUILD.match("edit:build:5")["build_id"], int)  # type: ignore[index]

    @pytest.mark.parametrize(
        ("params", "match"),
        [
            ({}, "missing"),
            ({"build_id": 5, "extra": 1}, "unknown"),
            ({"build_id": ""}, "cannot match the id it built"),
            ({"build_id": "a:b"}, "cannot match the id it built"),
            ({"build_id": "abc"}, "cannot match the id it built"),
        ],
    )
    def test_an_id_this_route_could_not_match_back_is_refused(self, params: dict, match: str) -> None:
        with pytest.raises(ValueError, match=match):
            EDIT_BUILD.id(**params)

    def test_an_over_budget_id_is_a_layout_invariant_not_a_bad_argument(self) -> None:
        # Distinct from the cases above: the value is a fine `int`, Discord's limit is what
        # rejects it, so it fails as a layout invariant and not as a call error.
        with pytest.raises(LayoutInvariantError, match="over the 100"):
            EDIT_BUILD.id(build_id=10**200)

    @pytest.mark.parametrize(
        ("fmt", "match"),
        [
            ("", "non-empty"),
            ("a:{x}:{x}", "more than once"),
            ("a:{1x}", "not a usable parameter name"),
            ("a:{x:>4}", "unknown converter"),
            ("a:build-{id}", "must be a literal or one"),
            ("a:{x}{y}", "must be a literal or one"),
            ("a::b", "is empty"),
            ("a:{x:float}", "unknown converter"),
            ("a:{x!r}", "may not carry a conversion"),
        ],
    )
    def test_unusable_formats_are_rejected(self, fmt: str, match: str) -> None:
        with pytest.raises(ValueError, match=match):
            sl.routing.Route(fmt)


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

    async def test_a_handler_takes_its_route_parameters_by_name(self) -> None:
        seen: list[int] = []
        router = Router()

        @router.route(EDIT_BUILD)
        async def edit(_interaction, build_id: int) -> None:
            seen.append(build_id)

        await router.dispatch(interaction_harness(), "edit:build:42")
        assert seen == [42]

    async def test_a_handler_may_ignore_parameters_it_does_not_need(self) -> None:
        seen: list[str] = []
        router = Router()

        @router.route(EDIT_BUILD)
        async def edit(_interaction) -> None:
            seen.append("called")

        await router.dispatch(interaction_harness(), "edit:build:42")
        assert seen == ["called"]

    async def test_a_handler_taking_kwargs_receives_every_parameter(self) -> None:
        seen: list[dict[str, object]] = []
        router = Router()

        @router.route(EDIT_BUILD)
        async def edit(_interaction, **params) -> None:
            seen.append(params)

        await router.dispatch(interaction_harness(), "edit:build:42")
        assert seen == [{"build_id": 42}]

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

    def test_a_select_handler_must_accept_selected_values(self) -> None:
        router = Router()

        with pytest.raises(ValueError, match="selected values"):

            @router.select(POLL_CLOSE)  # type: ignore[arg-type]
            async def close(_interaction) -> None: ...

    async def test_button_and_select_registrations_may_share_one_route_id(self) -> None:
        seen: list[str] = []
        router = Router()

        @router.route(POLL_CLOSE)
        async def close_button(_interaction) -> None:
            seen.append("button")

        @router.select(POLL_CLOSE)
        async def close_select(_interaction, _values: tuple[str, ...]) -> None:
            seen.append("select")

        await router.dispatch(interaction_harness(), "poll:close")
        await router.dispatch(
            interaction_harness(),
            "poll:close",
            component=squid_ui.ext.discord.routing.RouteComponent.SELECT,
            values=("now",),
        )  # type: ignore[arg-type]

        assert seen == ["button", "select"]

    def test_describe_returns_stable_public_route_metadata(self) -> None:
        router = Router()

        @router.select(EDIT_BUILD)
        async def edit(_interaction, _values: tuple[str, ...], build_id: int) -> None: ...

        assert router.describe() == (
            squid_ui.ext.discord.routing.RouteDescription(
                component=squid_ui.ext.discord.routing.RouteComponent.SELECT,
                format=EDIT_BUILD.format,
                params=(("build_id", "int"),),
                aliases=EDIT_BUILD.aliases,
                handler_module=edit.__module__,
                handler_qualname=edit.__qualname__,
            ),
        )

    def test_a_handler_asking_for_a_parameter_the_route_lacks_fails_at_import(self) -> None:
        # The typo that would otherwise surface as a failed click in production.
        router = Router()

        with pytest.raises(ValueError, match=r"asks for \['biuld_id'\]"):

            @router.route(EDIT_BUILD)
            async def edit(_interaction, biuld_id: int) -> None: ...

    async def test_a_route_may_be_spelled_inline_as_its_format_string(self) -> None:
        # Naming a `Route` only pays when something outside this module builds ids from it.
        seen: list[int] = []
        router = Router()

        @router.route("edit:build:{build_id:int}")
        async def edit(_interaction, build_id: int) -> None:
            seen.append(build_id)

        await router.dispatch(interaction_harness(), "edit:build:7")
        assert seen == [7]

    def test_a_handler_taking_no_arguments_at_all_is_refused(self) -> None:
        with pytest.raises(ValueError, match="must take the interaction"):
            Router().add(POLL_CLOSE, lambda: None)  # type: ignore[arg-type]

    async def test_a_retired_route_is_logged_rather_than_raised(self) -> None:
        # Buttons outlive the code that answered them; an unknown id must not crash dispatch.
        await Router().dispatch(interaction_harness(), "gone:forever")

    async def test_a_retired_namespaced_route_gets_a_friendly_response(self) -> None:
        seen: list[object] = []

        async def gone(interaction) -> None:
            seen.append(interaction)

        router = Router(namespace="r", on_gone=gone)
        interaction = interaction_harness()
        await router.dispatch(interaction, "r:retired:control")
        await router.dispatch(interaction_harness(), "other:control")

        assert seen == [interaction]

    def test_a_namespace_requires_a_gone_handler(self) -> None:
        with pytest.raises(ValueError, match="on_gone"):
            Router(namespace="r")

    def test_canonical_routes_stay_inside_the_reserved_namespace(self) -> None:
        async def gone(_interaction) -> None: ...

        router = Router(namespace="r", on_gone=gone)
        with pytest.raises(ValueError, match="must live under"):
            router.add(POLL_CLOSE, _noop)
        with pytest.raises(ValueError, match="must live under"):
            router.add(sl.routing.Route("{prefix:int}:poll:close"), _noop)

        router.add(sl.routing.Route("r:polls:close", aliases=("poll:close",)), _noop)

    @pytest.mark.parametrize("route", ["ctl:fixed:route", "{prefix}:fixed:route"])
    def test_routes_cannot_enter_the_message_root_namespace(self, route: str) -> None:
        with pytest.raises(ValueError, match="mount namespace"):
            Router().add(sl.routing.Route(route), _noop)

    def test_aliases_cannot_enter_the_message_root_namespace(self) -> None:
        with pytest.raises(ValueError, match="mount namespace"):
            Router().add(sl.routing.Route("new:{value}", aliases=("ctl:{value}",)), _noop)

    @pytest.mark.parametrize(
        ("prefix", "aliases"),
        [("ctl", ()), ("app", ("ctl:{value}",)), ("app", ("{value}:fixed",))],
    )
    def test_group_definitions_cannot_enter_the_mount_namespace(self, prefix: str, aliases: tuple[str, ...]) -> None:
        group = squid_ui.ext.discord.routing.RouteGroup(prefix)
        with pytest.raises(ValueError, match="mount namespace"):
            group.define("open:{value}", aliases=aliases)

    @pytest.mark.parametrize("namespace", ["ctl", squid_ui.ext.discord.routing.RouteGroup("ctl")])
    def test_retired_control_fallback_cannot_claim_the_mount_namespace(self, namespace) -> None:
        with pytest.raises(ValueError, match="mount namespace"):
            Router(namespace=namespace, on_gone=_noop)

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

    def test_one_template_covers_every_route_so_a_click_dispatches_once(self) -> None:
        router = Router()
        router.add(POLL_CLOSE, _noop)
        router.add(EDIT_BUILD, _noop)

        template = router.template()
        assert template.fullmatch("poll:close")
        assert template.fullmatch("edit:build:9")
        assert not template.fullmatch("something:else")
        assert "(?P<" not in template.pattern  # groups would collide across routes

    def test_a_namespaced_template_catches_retired_controls_only_inside_its_namespace(self) -> None:
        async def gone(_interaction) -> None: ...

        router = Router(namespace="r", on_gone=gone)
        router.add(sl.routing.Route("r:polls:close", aliases=("poll:close",)), _noop)

        template = router.template()
        assert template.fullmatch("r:polls:close")
        assert template.fullmatch("poll:close")
        assert template.fullmatch("r:retired:control")
        assert not template.fullmatch("ctl:mount:1:key")
        assert not template.fullmatch("other:control")

    def test_an_empty_router_matches_nothing(self) -> None:
        assert not Router().template().fullmatch("anything")

    @pytest.mark.parametrize("timeout", [0, 3, -1])
    def test_the_acknowledgement_timeout_stays_inside_discords_deadline(self, timeout: float) -> None:
        with pytest.raises(ValueError, match="below Discord's 3-second limit"):
            Router(acknowledgement_timeout=timeout)

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            # The case a sampled check misses: neither route's own sample id exposes it, but
            # both match "foo:bar:baz".
            ("foo:{x}:baz", "foo:bar:{y}"),
            ("poll:close", "poll:{action}"),
            ("edit:{kind}:{id}", "edit:build:{build_id}"),
        ],
    )
    def test_routes_that_share_any_id_are_rejected(self, first: str, second: str) -> None:
        router = Router()
        router.add(sl.routing.Route(first), _noop)

        with pytest.raises(ValueError, match="overlaps"):
            router.add(sl.routing.Route(second), _noop)

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (
                sl.routing.Route("new:one:{value}", aliases=("legacy:{value}:one",)),
                sl.routing.Route("new:two:{other}", aliases=("legacy:fixed:{other}",)),
            ),
            (sl.routing.Route("new:one:{value}", aliases=("old:{value}:one",)), sl.routing.Route("old:fixed:{other}")),
        ],
    )
    def test_aliases_participate_in_exact_overlap_detection(
        self, first: sl.routing.Route, second: sl.routing.Route
    ) -> None:
        router = Router()
        router.add(first, _noop)

        with pytest.raises(ValueError, match="overlaps"):
            router.add(second, _noop)

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            ("edit:build:{id}", "edit:vote:{id}"),
            # A literal only shadows a parameter whose converter would accept it.
            ("remove:role:redstoner", "remove:role:{id:int}"),
            ("a:{x}", "a:{x}:{y}"),
        ],
    )
    def test_disjoint_routes_coexist(self, first: str, second: str) -> None:
        router = Router()
        router.add(sl.routing.Route(first), _noop)
        router.add(sl.routing.Route(second), _noop)

        assert len(router._routes) == 2

    def test_shadowing_routes_are_rejected(self) -> None:
        router = Router()
        router.add(POLL_CLOSE, _noop)

        with pytest.raises(ValueError, match="overlaps"):
            router.add(sl.routing.Route("poll:{action}"), _noop)

    async def test_re_registering_a_route_replaces_its_handler(self) -> None:
        # Loading an extension re-executes its module, so a reload registers again.
        seen: list[str] = []
        router = Router()
        router.add(POLL_CLOSE, _noop)

        async def replacement(_interaction) -> None:
            seen.append("replacement")

        router.add(sl.routing.Route("poll:close"), replacement)
        await router.dispatch(interaction_harness(), "poll:close")

        assert seen == ["replacement"]
        assert router.template().pattern == "(?:poll:close)"

    async def test_a_reload_still_works_once_the_template_is_built(self) -> None:
        router = Router()
        router.add(POLL_CLOSE, _noop)
        router._registered = True

        router.add(sl.routing.Route("poll:close"), _noop)  # a reload leaves the template unchanged
        with pytest.raises(RuntimeError, match="cannot change aliases"):
            router.add(sl.routing.Route("poll:close", aliases=("poll:end",)), _noop)
        with pytest.raises(RuntimeError, match=r"before Router\.register"):
            router.add(EDIT_BUILD, _noop)

    def test_a_replacement_with_new_aliases_is_checked_against_other_routes(self) -> None:
        router = Router()
        router.add(sl.routing.Route("new:one:{value}"), _noop)
        router.add(sl.routing.Route("legacy:fixed:{other}"), _noop)

        with pytest.raises(ValueError, match="overlaps"):
            router.add(sl.routing.Route("new:one:{value}", aliases=("legacy:{value}:one",)), _noop)

    def test_the_generated_dispatch_item_accepts_its_own_ids(self) -> None:
        router = Router()
        router.add(EDIT_BUILD, _noop)

        # DynamicItem's own constructor validates the id against the template.
        item = _dispatch_item(router)(discord.ui.Button(label="Edit", custom_id="edit:build:7"))

        assert item.custom_id == "edit:build:7"

    async def test_one_generated_dispatch_item_carries_select_values(self) -> None:
        seen: list[tuple[str, ...]] = []
        router = Router()

        @router.select(POLL_CLOSE)
        async def close(_interaction, values: tuple[str, ...]) -> None:
            seen.append(values)

        select = discord.ui.Select(
            custom_id="poll:close",
            options=[discord.SelectOption(label="Now", value="now")],
        )
        select._values = ["now"]
        item = _dispatch_item(router)(select)
        await item.callback(interaction_harness())

        assert seen == [("now",)]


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

    def test_a_namespace_group_is_an_ordinary_one_segment_group(self) -> None:
        nested = squid_ui.ext.discord.routing.RouteGroup("r", "polls")

        with pytest.raises(ValueError, match="exactly one prefix segment"):
            Router(namespace=nested, on_gone=_noop)

    @pytest.mark.parametrize("prefix", [(), ("{kind}",), ("bad:prefix",)])
    def test_group_prefixes_are_nonempty_literal_segments(self, prefix: tuple[str, ...]) -> None:
        with pytest.raises(ValueError, match=r"route group|literal segment"):
            squid_ui.ext.discord.routing.RouteGroup(*prefix)

    def test_sibling_groups_are_checked_for_identity_overlap(self) -> None:
        root = squid_ui.ext.discord.routing.RouteGroup("r")
        first = root.group("polls")
        second = root.group("polls")
        first.define("{action}")
        assert second is first
        with pytest.raises(ValueError, match="overlaps"):
            second.define("close")

    def test_a_group_from_another_namespace_is_rejected(self) -> None:
        router = Router(namespace="r", on_gone=_noop)
        foreign = squid_ui.ext.discord.routing.RouteGroup("other")

        with pytest.raises(ValueError, match="does not belong"):
            router.include(foreign)

    def test_including_an_existing_descendant_is_a_no_op(self) -> None:
        root = squid_ui.ext.discord.routing.RouteGroup("r")
        polls = root.group("polls")
        route = polls.define("close")
        assert polls.define("close") is route
        polls.add(route, _noop)
        router = Router(namespace=root, on_gone=_noop)

        router.include(polls)

        assert len(router._groups) == 1
        assert router.describe()[0].group_prefix == "r:polls"

    def test_every_defined_identity_needs_a_handler_before_registration(self) -> None:
        root = squid_ui.ext.discord.routing.RouteGroup("r")
        root.group("polls").define("close")
        router = Router(namespace=root, on_gone=_noop)

        with pytest.raises(RuntimeError, match="identities without handlers"):
            router.register(_FakeClient())  # type: ignore[arg-type]

    def test_identity_and_group_structure_freeze_at_registration(self) -> None:
        root = squid_ui.ext.discord.routing.RouteGroup("r")
        polls = root.group("polls")
        route = polls.define("close")
        polls.add(route, _noop)
        router = Router(namespace=root, on_gone=_noop)
        router.register(_FakeClient())  # type: ignore[arg-type]

        assert root.group("polls") is polls
        assert polls.define("close") is route
        with pytest.raises(ValueError, match="changed aliases"):
            polls.define("close", aliases=("old:close",))
        with pytest.raises(RuntimeError, match="before the route group is registered"):
            polls.define("refresh")
        with pytest.raises(RuntimeError, match="before registration"):
            root.group("builds")

    async def test_a_frozen_group_accepts_same_identity_handler_replacement(self) -> None:
        root = squid_ui.ext.discord.routing.RouteGroup("r")
        polls = root.group("polls")
        route = polls.define("close")
        polls.add(route, _noop)
        router = Router(namespace=root, on_gone=_noop)
        router.register(_FakeClient())  # type: ignore[arg-type]
        seen: list[str] = []

        async def replacement(_interaction) -> None:
            seen.append("replacement")

        polls.add(route, replacement)
        await router.dispatch(interaction_harness(), route.id())

        assert seen == ["replacement"]


class TestMiddleware:
    def test_the_base_class_requires_dispatch(self) -> None:
        with pytest.raises(TypeError, match="abstract"):
            cast(Any, squid_ui.ext.discord.routing.Middleware)()

    @pytest.mark.parametrize("on_group", [False, True])
    async def test_keyed_middleware_reloads_in_place_after_registration(self, on_group: bool) -> None:
        seen: list[str] = []

        class Record(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            def __init__(self, name: str) -> None:
                self.name = name

            @override
            async def dispatch(
                self,
                request: squid_ui.ext.discord.routing.RouteRequest[discord.Client],
                proceed: squid_ui.ext.discord.routing.RouteProceed,
            ) -> None:
                seen.append(self.name)
                await proceed()

        root = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        router = Router(namespace=root, on_gone=_noop)
        owner = root if on_group else router
        owner.add_middleware(Record("old"), key="policy")
        owner.add_middleware(Record("last"))

        @root.route("test")
        async def handle(interaction: discord.Interaction[discord.Client]) -> None:
            seen.append("handler")

        router.register(_FakeClient())  # type: ignore[arg-type]
        owner.add_middleware(Record("new"), key="policy")
        with pytest.raises(RuntimeError, match="before"):
            owner.add_middleware(Record("extra"), key="extra")
        await router.dispatch(interaction_harness(), handle.id())

        assert seen == ["new", "last", "handler"]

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

    async def test_middleware_may_handle_an_inner_exception(self) -> None:
        seen: list[str] = []

        async def on_error(interaction, error: Exception, source: str) -> None:
            seen.append("router-error")

        class Catch(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                try:
                    await proceed()
                except RuntimeError:
                    seen.append("caught")

        router = Router(on_error=on_error)
        router.add_middleware(Catch())

        @router.route(POLL_CLOSE)
        async def fail(_interaction) -> None:
            raise RuntimeError("boom")

        await router.dispatch(interaction_harness(), POLL_CLOSE.id())

        assert seen == ["caught"]

    async def test_unhandled_errors_cross_the_whole_onion_before_the_error_hook(self) -> None:
        seen: list[str] = []

        async def on_error(interaction, error: Exception, source: str) -> None:
            seen.append("router-error")

        class Observe(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                seen.append("before")
                try:
                    await proceed()
                finally:
                    seen.append("after")

        router = Router(on_error=on_error)
        router.add_middleware(Observe())

        @router.route(POLL_CLOSE)
        async def fail(_interaction) -> None:
            raise RuntimeError("boom")

        await router.dispatch(interaction_harness(), POLL_CLOSE.id())

        assert seen == ["before", "after", "router-error"]

    async def test_proceed_is_one_shot(self) -> None:
        errors: list[Exception] = []

        async def on_error(interaction, error: Exception, source: str) -> None:
            errors.append(error)

        class Twice(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                await proceed()
                await proceed()

        router = Router(on_error=on_error)
        router.add_middleware(Twice())
        router.add(POLL_CLOSE, _noop)

        await router.dispatch(interaction_harness(), POLL_CLOSE.id())

        assert len(errors) == 1
        assert "only be called once" in str(errors[0])

    async def test_proceed_expires_when_middleware_returns(self) -> None:
        saved: list[squid_ui.ext.discord.routing.RouteProceed] = []

        class Save(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                saved.append(proceed)

        router = Router()
        router.add_middleware(Save())
        router.add(POLL_CLOSE, _noop)
        await router.dispatch(interaction_harness(), POLL_CLOSE.id())

        with pytest.raises(RuntimeError, match="only valid during"):
            await saved[0]()

    async def test_instances_are_idempotent_only_by_identity(self) -> None:
        seen: list[str] = []

        class Record(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                seen.append("middleware")
                await proceed()

        first = Record()
        router = Router()
        router.add_middleware(first)
        router.add_middleware(first)
        router.add_middleware(Record())
        router.add(POLL_CLOSE, _noop)

        await router.dispatch(interaction_harness(), POLL_CLOSE.id())

        assert seen == ["middleware", "middleware"]

    async def test_request_facts_are_immutable_and_distinguish_aliases(self) -> None:
        requests: list[squid_ui.ext.discord.routing.RouteRequest[discord.Client]] = []

        class Capture(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                requests.append(request)
                await proceed()

        root = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        builds = root.group("builds")
        edit = builds.define("{build_id:int}:edit", aliases=("edit:build:{build_id:int}",))
        builds.add(edit, _noop)
        router = Router(namespace=root, on_gone=_noop)
        router.add_middleware(Capture())

        await router.dispatch(interaction_harness(), "edit:build:7")
        await router.dispatch(interaction_harness(), "r:retired")

        matched, gone = requests
        assert matched.route is edit
        assert matched.params == {"build_id": 7}
        assert matched.group_prefix == "r:builds"
        assert matched.matched_alias
        with pytest.raises(TypeError):
            cast(dict[str, Any], matched.params)["build_id"] = 8
        assert gone.route is None
        assert gone.params == {}
        assert gone.group_prefix is None
        assert not gone.matched_alias

    def test_descriptions_include_effective_middleware_provenance(self) -> None:
        class RouterPolicy(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                await proceed()

        class GroupPolicy(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                await proceed()

        root = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        polls = root.group("polls")
        close = polls.define("close")
        polls.add(close, _noop)
        router = Router(namespace=root, on_gone=_noop)
        router.add_middleware(RouterPolicy())
        polls.add_middleware(GroupPolicy())

        assert router.describe()[0].middleware == (
            f"{__name__}.TestMiddleware.test_descriptions_include_effective_middleware_provenance.<locals>.RouterPolicy",
            f"{__name__}.TestMiddleware.test_descriptions_include_effective_middleware_provenance.<locals>.GroupPolicy",
        )

    async def test_middleware_follows_its_group_when_prefixes_coincide(self) -> None:
        seen: list[str] = []

        class Guard(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                seen.append("guard")

        async def handler(interaction) -> None:
            seen.append("handler")

        first = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("feature")
        second = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("feature")
        first.add(first.define("public"), handler)
        handle = second.add(second.define("restricted"), handler)
        second.add_middleware(Guard())
        router = Router[discord.Client]()
        router.include(first)
        router.include(second)
        router.register(_FakeClient())  # type: ignore[arg-type]

        await router.dispatch(interaction_harness(), handle.id())
        assert seen == ["guard"]
        assert router.describe()[1].middleware == (f"{__name__}.{Guard.__qualname__}",)

    def test_middleware_freezes_at_registration(self) -> None:
        class Policy(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                await proceed()

        root = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        polls = root.group("polls")
        close = polls.define("close")
        polls.add(close, _noop)
        router = Router(namespace=root, on_gone=_noop)
        router.register(_FakeClient())  # type: ignore[arg-type]

        with pytest.raises(RuntimeError, match="before registration"):
            router.add_middleware(Policy())
        with pytest.raises(RuntimeError, match="before registration"):
            polls.add_middleware(Policy())


class TestAcknowledgement:
    @pytest.mark.parametrize("remote", [False, True])
    async def test_watchdog_losing_to_an_inflight_response_does_not_log_failure(
        self, remote: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        responding = anyio.Event()
        collided = anyio.Event()
        interaction = interaction_harness()
        router = Router(acknowledgement_timeout=0.01)

        async def send(**fields: Any) -> None:
            responding.set()
            await collided.wait()
            interaction.response._done = True

        async def defer() -> None:
            await responding.wait()
            collided.set()
            if remote:
                raise sd.http_error(400, code=40060, message="Interaction has already been acknowledged.")
            raise discord.InteractionResponded(interaction)

        interaction.response.send_message.callback = send
        interaction.response.defer.callback = defer

        @router.route(POLL_CLOSE)
        async def respond(current: discord.Interaction[Any]) -> None:
            await current.response.send_message()

        with anyio.fail_after(1):
            await router.dispatch(interaction, POLL_CLOSE.id())

        interaction.response.send_message.assert_awaited_once()
        interaction.response.defer.assert_awaited_once()
        assert not caplog.records

    async def test_initial_response_losing_to_watchdog_delivers_the_payload(self) -> None:
        deferred = anyio.Event()
        interaction = interaction_harness()
        profiler = MemoryProfiler()
        router = Router(acknowledgement_timeout=0.01, profiler=profiler)
        original_defer = interaction.response.defer.callback

        async def defer() -> None:
            await original_defer()
            deferred.set()

        async def send(**fields: Any) -> None:
            await deferred.wait()
            raise sd.http_error(400, code=40060, message="Interaction has already been acknowledged.")

        interaction.response.defer.callback = defer
        interaction.response.send_message.callback = send
        interaction.followup.send.result = sd.message_harness(message_id=42, ephemeral=True)

        @router.route(POLL_CLOSE)
        async def respond(current: discord.Interaction[Any]) -> None:
            destination = squid_ui.ext.discord.delivery.respond_to(current, ephemeral=True, wait=True)
            result = await destination(render_static([sl.paragraph("editor")]))
            assert result.message_id == 42

        with anyio.fail_after(1):
            await router.dispatch(interaction, POLL_CLOSE.id())

        interaction.response.send_message.assert_awaited_once()
        interaction.response.defer.assert_awaited_once()
        interaction.followup.send.assert_awaited_once()
        assert interaction.followup.send.await_args.kwargs["ephemeral"]
        assert profiler.snapshot().deadline_misses[0].result.status is TraceStatus.COMPLETED

    async def test_acknowledgement_logs_other_http_errors(self, caplog: pytest.LogCaptureFixture) -> None:
        interaction = interaction_harness()
        interaction.response.defer.error = sd.http_error(400, code=50035)

        router = Router()
        router.add(POLL_CLOSE, _noop)
        await router.dispatch(interaction, POLL_CLOSE.id())

        assert not interaction.response.is_done()

        assert "could not acknowledge route:poll:close" in caplog.text

    async def test_a_handler_that_returns_without_responding_is_acknowledged(self) -> None:
        interaction = interaction_harness()
        router = Router()
        router.add(POLL_CLOSE, _noop)

        await router.dispatch(interaction, POLL_CLOSE.id())

        interaction.response.defer.assert_awaited_once_with()
        assert interaction.response.is_done()

    async def test_delayed_route_is_acknowledged_before_the_handler(self) -> None:
        interaction = interaction_harness()
        interaction.created_at = discord.utils.utcnow() - timedelta(seconds=2)
        router = Router(acknowledgement_timeout=1.5)
        observed = []

        @router.route(POLL_CLOSE)
        async def respond(current) -> None:
            observed.append(current.response.is_done())

        await router.dispatch(interaction, POLL_CLOSE.id())
        assert observed == [True]
        interaction.response.defer.assert_awaited_once()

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

    async def test_an_initial_handler_response_is_not_overwritten(self) -> None:
        interaction = interaction_harness()
        router = Router()

        @router.route(POLL_CLOSE)
        async def respond(current) -> None:
            await current.response.send_message()

        await router.dispatch(interaction, POLL_CLOSE.id())

        interaction.response.send_message.assert_awaited_once_with()
        interaction.response.defer.assert_not_awaited()

    async def test_a_modal_response_is_not_overwritten(self) -> None:
        interaction = interaction_harness()
        router = Router()

        @router.route(POLL_CLOSE)
        async def respond(current) -> None:
            await current.response.send_modal(object())

        await router.dispatch(interaction, POLL_CLOSE.id())

        interaction.response.send_modal.assert_awaited_once()
        interaction.response.defer.assert_not_awaited()

    async def test_an_error_hook_may_spend_the_response_slot(self) -> None:
        interaction = interaction_harness()

        async def hook(interaction, error, source: str) -> None:
            await interaction.response.send_message()

        router = Router(on_error=hook)

        @router.route(POLL_CLOSE)
        async def fail(_interaction) -> None:
            raise RuntimeError("boom")

        await router.dispatch(interaction, POLL_CLOSE.id())

        interaction.response.send_message.assert_awaited_once_with()
        interaction.response.defer.assert_not_awaited()


class TestProfiling:
    async def test_route_trace_profiles_middleware_handler_and_acknowledgement(self) -> None:
        class Continue(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                await proceed()

        profiler = MemoryProfiler()
        interaction = interaction_harness()
        router = Router(profiler=profiler)
        router.add_middleware(Continue())

        @router.route(POLL_CLOSE)
        async def close(current) -> None:
            await current.response.send_message()

        await router.dispatch(interaction, POLL_CLOSE.id())

        trace = profiler.snapshot().recent[0]
        assert trace.operation is OperationKind.ROUTE_DISPATCH
        assert trace.name == POLL_CLOSE.format
        assert trace.result.status is TraceStatus.COMPLETED
        spans = {span.name: span for span in trace.spans}
        # Module qualification can exceed the profiler limit, so apply its truncation here too.
        middleware_name = f"middleware:{__name__}.TestProfiling.test_route_trace_profiles_middleware_handler_and_acknowledgement.<locals>.Continue"[
            :_MAX_NAME_LENGTH
        ]
        assert {"acknowledgement", middleware_name, "handler"} <= spans.keys()
        assert (
            dict((attribute.key, attribute.value) for attribute in spans["acknowledgement"].attributes)["source"]
            == "handler"
        )

    async def test_short_circuit_and_caught_failure_remain_distinct(self) -> None:
        class Stop(squid_ui.ext.discord.routing.Middleware[discord.Client]):
            @override
            async def dispatch(self, request, proceed) -> None:
                pass

        profiler = MemoryProfiler()
        router = Router(profiler=profiler)
        router.add_middleware(Stop())
        router.add(POLL_CLOSE, _noop)

        await router.dispatch(interaction_harness(), POLL_CLOSE.id())

        trace = profiler.snapshot().recent[0]
        assert trace.result.status is TraceStatus.COMPLETED
        assert trace.result.detail == "short_circuited"
        assert all(span.name != "handler" for span in trace.spans)

    async def test_watchdog_defer_marks_the_route_deadline_miss(self) -> None:
        profiler = MemoryProfiler()
        router = Router(acknowledgement_timeout=0.01, profiler=profiler)

        @router.route(POLL_CLOSE)
        async def slow(_interaction) -> None:
            await anyio.sleep(0.03)

        await router.dispatch(interaction_harness(), POLL_CLOSE.id())

        trace = profiler.snapshot().deadline_misses[0]
        acknowledgement = next(span for span in trace.spans if span.name == "acknowledgement")
        assert trace.deadline_missed
        assert (
            dict((attribute.key, attribute.value) for attribute in acknowledgement.attributes)["source"] == "watchdog"
        )


class TestDrawing:
    def test_a_sessionless_document_may_carry_a_routed_control(self) -> None:
        document = sl.section(
            sl.actions(
                sl.routed_action("Close poll", POLL_CLOSE.id(), key="close", tone=sl.Tone.DANGER),
                key="c",
                overflow="menu",
            ),
            title=sl.heading("Poll"),
        )

        view = sd.static_view([document])
        buttons = [child for child in view.walk_children() if isinstance(child, discord.ui.Button)]

        assert [(button.custom_id, button.style) for button in buttons] == [("poll:close", discord.ButtonStyle.danger)]

    def test_a_routed_button_places_exactly_where_a_primitive_asks(self) -> None:
        document = Panel((Row((RoutedButton("Edit", EDIT_BUILD.id(build_id=3)),)),))

        view = sd.static_view([document])
        buttons = [child for child in view.walk_children() if isinstance(child, discord.ui.Button)]

        assert [button.custom_id for button in buttons] == ["edit:build:3"]

    def test_a_routed_button_keeps_out_of_discord_pys_dispatch_table(self) -> None:
        # Its only dispatch path must be the router's. A stored button would take a second,
        # no-op dispatch that resets the surrounding view's timeout expiry.
        document = Panel((Row((RoutedButton("Close", "poll:close"),)),))
        view = sd.static_view(document)

        button = query(view, select_node(discord.ui.Button)).all()[0].node
        assert button.custom_id == "poll:close"
        assert not button.is_dispatchable()

    def test_an_over_budget_custom_id_is_refused_however_it_was_built(self) -> None:
        # `Route.id` refuses this earlier, but a hand-built or decoded node never passes
        # through it, so the drawing gate has to be the backstop.
        document = Panel((Row((RoutedButton("Edit", "x" * 500),)),))

        with pytest.raises(CompositionInfeasibleError):
            render_static(document)

    def test_a_bound_control_still_needs_a_session(self) -> None:
        document = sl.actions(sl.action("Press", _press, key="press"), key="c", overflow="menu")

        with pytest.raises(TypeError, match="require a mounted Discord frontend"):
            render_static([document])

    def test_a_routed_scene_round_trips_through_the_codec(self) -> None:
        document = sl.section(
            sl.actions(sl.routed_action("Edit", EDIT_BUILD.id(build_id=3), key="e"), key="c", overflow="menu")
        )

        planned = sl.planning.plan(document, target=squid_ui.ext.discord.DISCORD_V2_DPY27).scene
        payload = sl.scene.Codec.dumps(planned)

        assert "routed_button" in sl.scene.Codec.schema()["$defs"]
        assert '"route_id":"edit:build:3"' in payload
        assert '"custom_id"' not in payload
        assert sl.scene.Codec.loads(payload) == planned
        row = planned.expect_body(discord_scene.ComponentsV2).children[0].children[0]  # type: ignore[union-attr]
        assert isinstance(row, discord_scene.Row)
        assert row.items == (discord_scene.RoutedButton("Edit", "edit:build:3"),)

    def test_the_old_scene_custom_id_field_is_not_accepted(self) -> None:
        document = sl.actions(sl.routed_action("Close", POLL_CLOSE.id(), key="close"), key="c", overflow="menu")
        payload = sl.scene.Codec.to_dict(sl.planning.plan(document, target=squid_ui.ext.discord.DISCORD_V2_DPY27).scene)
        routed = payload["body"]["children"][0]["items"][0]
        routed["custom_id"] = routed.pop("route_id")

        with pytest.raises(ValueError, match="route_id"):
            sl.scene.Codec.from_dict(payload)

    def test_the_html_preview_emits_the_route(self) -> None:
        document = sl.actions(sl.routed_action("Close", POLL_CLOSE.id(), key="close"), key="c", overflow="menu")

        html = squid_ui.ext.discord.preview.DiscordPreviewRenderer().draw(
            sl.planning.plan(document, target=squid_ui.ext.discord.DISCORD_V2_DPY27).scene
        )

        assert 'data-route-id="poll:close"' in html

    def test_explicit_routed_choices_draw_a_sessionless_select(self) -> None:
        document = sl.routed_choices(
            sl.choice("One", key="one", description="First"),
            sl.choice("Two", key="two"),
            route_id="pick:build:3",
            key="picker",
            placeholder="Choose",
        )

        planned = sl.planning.plan(document, target=squid_ui.ext.discord.DISCORD_V2_DPY27).scene
        assert planned.expect_body(discord_scene.ComponentsV2).children == (
            discord_scene.RoutedSelect(
                (discord_scene.Option("One", "one", "First"), discord_scene.Option("Two", "two")),
                "pick:build:3",
                "Choose",
            ),
        )
        payload = sl.scene.Codec.dumps(planned)
        assert '"kind":"routed_select"' in payload
        assert sl.scene.Codec.loads(payload) == planned

        view = sd.static_view(document)
        select = query(view, select_node(discord.ui.Select)).all()[0].node
        assert select.custom_id == "pick:build:3"
        assert [option.value for option in select.options] == ["one", "two"]
        assert not select.is_dispatchable()

        html = squid_ui.ext.discord.preview.DiscordPreviewRenderer().draw(planned)
        assert 'data-route-id="pick:build:3"' in html

    def test_a_primitive_routed_select_draws_without_a_binding(self) -> None:
        document = RoutedSelect((Option("One", "one"),), "pick:one")

        select = query(render_static(document).layout, select_node(discord.ui.Select)).all()[0].node
        assert select.custom_id == "pick:one"

    def test_routed_choices_do_not_invent_session_pagination(self) -> None:
        document = sl.routed_choices(
            *(sl.choice(str(index), key=str(index)) for index in range(26)),
            route_id="pick:many",
            key="picker",
        )

        with pytest.raises(CompositionInfeasibleError):
            sl.planning.plan(document, target=squid_ui.ext.discord.DISCORD_V2_DPY27)

    def test_routed_choices_need_an_available_option(self) -> None:
        document = sl.routed_choices(
            sl.choice("Gone", key="gone", available=False),
            route_id="pick:none",
            key="picker",
        )

        with pytest.raises(CompositionInfeasibleError):
            sl.planning.plan(document, target=squid_ui.ext.discord.DISCORD_V2_DPY27)


class _FakeClient:
    """Weak-referenceable stand-in recording what `register` installs."""

    def __init__(self) -> None:
        self.items: list[type] = []

    def add_dynamic_items(self, *items: type) -> None:
        self.items.extend(items)


class TestHandlerKinds:
    def test_a_keyword_only_interaction_fails_at_import(self) -> None:
        async def broken(*, interaction) -> None: ...

        with pytest.raises(ValueError, match="positionally"):
            Router().add(POLL_CLOSE, broken)

    def test_a_kwargs_only_handler_fails_at_import(self) -> None:
        # `**kwargs` alone passes the arity check but cannot bind the interaction.
        async def broken(**kwargs) -> None: ...

        with pytest.raises(ValueError, match="positionally"):
            Router().add(POLL_CLOSE, broken)

    def test_a_positional_only_route_parameter_fails_at_import(self) -> None:
        async def broken(_interaction, build_id, /) -> None: ...

        with pytest.raises(ValueError, match="passed by name"):
            Router().add(EDIT_BUILD, broken)

    async def test_a_star_args_handler_still_binds_the_interaction(self) -> None:
        seen: list[object] = []

        async def catch_all(*args) -> None:
            seen.append(args)

        router = Router()
        router.add(POLL_CLOSE, catch_all)
        interaction = interaction_harness()
        await router.dispatch(interaction, "poll:close")
        assert seen == [(interaction,)]


class TestClientRegistration:
    def test_installed_routers_have_a_public_read_only_snapshot(self) -> None:
        client = _FakeClient()
        first, second = Router(), Router()
        first.add(POLL_CLOSE, _noop)
        second.add(EDIT_BUILD, _noop)

        first.register(client)  # type: ignore[arg-type]
        second.register(client)  # type: ignore[arg-type]

        assert squid_ui.ext.discord.routing.routers(client) == (first, second)  # type: ignore[arg-type]

    def test_registration_can_be_retried_after_client_failure(self) -> None:
        class RetryClient(_FakeClient):
            fail = True

            @override
            def add_dynamic_items(self, *items: type) -> None:
                if self.fail:
                    self.fail = False
                    raise RuntimeError("installation unavailable")
                super().add_dynamic_items(*items)

        client = RetryClient()
        group = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("feature")
        group.add(group.define("first"), _noop)
        router = Router[discord.Client]()
        router.include(group)
        with pytest.raises(RuntimeError, match="installation unavailable"):
            router.register(client)  # type: ignore[arg-type]
        assert not squid_ui.ext.discord.routing.routers(client)  # type: ignore[arg-type]
        group.add(group.define("second"), _noop)
        router.register(client)  # type: ignore[arg-type]
        assert len(client.items) == 1

    def test_registering_the_same_pair_again_is_a_no_op(self) -> None:
        client = _FakeClient()
        router = Router()
        router.add(POLL_CLOSE, _noop)

        router.register(client)  # type: ignore[arg-type]
        router.register(client)  # type: ignore[arg-type]

        assert len(client.items) == 1

    def test_one_router_may_serve_two_clients(self) -> None:
        router = Router()
        router.add(POLL_CLOSE, _noop)
        first, second = _FakeClient(), _FakeClient()

        router.register(first)  # type: ignore[arg-type]
        router.register(second)  # type: ignore[arg-type]

        assert len(first.items) == len(second.items) == 1

    def test_disjoint_routers_share_a_client(self) -> None:
        client = _FakeClient()
        polls, builds = Router(), Router()
        polls.add(POLL_CLOSE, _noop)
        builds.add(EDIT_BUILD, _noop)

        polls.register(client)  # type: ignore[arg-type]
        builds.register(client)  # type: ignore[arg-type]

        assert len(client.items) == 2

    def test_a_second_router_with_an_overlapping_route_is_rejected(self) -> None:
        client = _FakeClient()
        first, second = Router(), Router()
        first.add(sl.routing.Route("poll:{action}"), _noop)
        second.add(POLL_CLOSE, _noop)
        first.register(client)  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="overlaps"):
            second.register(client)  # type: ignore[arg-type]
        assert len(client.items) == 1

    def test_a_route_entering_another_routers_namespace_is_rejected(self) -> None:
        # The namespaced router's template catches every id under its prefix, so the
        # plain router's clicks would also wake the namespaced router's gone hook.
        client = _FakeClient()
        namespaced = Router(namespace="vote", on_gone=_noop)
        namespaced.add(sl.routing.Route("vote:close:{poll_id:int}"), _noop)
        plain = Router()
        plain.add(sl.routing.Route("vote:up:{build_id:int}"), _noop)
        namespaced.register(client)  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="reserved namespace 'vote'"):
            plain.register(client)  # type: ignore[arg-type]

    def test_two_routers_reserving_one_namespace_are_rejected(self) -> None:
        client = _FakeClient()
        first = Router(namespace="v", on_gone=_noop)
        second = Router(namespace="v", on_gone=_noop)
        first.register(client)  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="both reserve"):
            second.register(client)  # type: ignore[arg-type]


async def _noop(_interaction) -> None: ...


async def _press(_event) -> None: ...


class TestRouteHandles:
    @pytest.mark.parametrize("grouped", [False, True])
    @pytest.mark.parametrize("select", [False, True])
    async def test_imported_handle_uses_reloaded_handler_and_metadata(self, grouped: bool, select: bool) -> None:
        group = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        router = Router(namespace=group, on_gone=_noop) if grouped else Router[discord.Client]()
        owner = group if grouped else router
        decorate = owner.select if select else owner.route
        component = (
            squid_ui.ext.discord.routing.RouteComponent.SELECT
            if select
            else squid_ui.ext.discord.routing.RouteComponent.BUTTON
        )
        seen: list[tuple[str, int | None]] = []

        async def original(interaction: discord.Interaction[discord.Client], *values: object, build_id: int) -> None:
            seen.append(("original", build_id))

        imported = decorate("edit:{build_id:int}")(original)
        identity = imported.route
        router.register(_FakeClient())  # type: ignore[arg-type]
        # Populate the frozen route table before replacing the handler.
        found = router.resolve(imported.id(build_id=5), component=component)
        assert found is not None and found[0].handler is original

        # Reload can switch from named parameters to **kwargs. Both dispatch and
        # retained imports must reach the replacement.
        async def replacement(
            interaction: discord.Interaction[discord.Client], *values: object, **params: object
        ) -> None:
            seen.append(("replacement", None))

        reloaded = decorate("edit:{build_id:int}")(replacement)
        assert reloaded is imported
        assert imported.route is identity
        assert imported.__wrapped__ is replacement
        assert imported.__qualname__ == replacement.__qualname__
        assert imported.id(build_id=5) == ("r:edit:5" if grouped else "edit:5")
        await imported(interaction_harness(), (), build_id=5)
        await router.dispatch(interaction_harness(), imported.id(build_id=5), component=component, values=("choice",))
        assert seen == [("replacement", None), ("replacement", None)]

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

    async def test_rebinding_keeps_in_flight_calls_on_the_original_handler(self) -> None:
        group = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        started = anyio.Event()
        finish = anyio.Event()
        seen: list[str] = []

        @group.route("edit")
        async def edit(interaction: discord.Interaction[discord.Client]) -> None:
            started.set()
            await finish.wait()
            seen.append("original")

        async def replacement(interaction: discord.Interaction[discord.Client]) -> None:
            seen.append("replacement")

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(edit, interaction_harness())
            await started.wait()
            assert group.add(edit.route, replacement) is edit
            await edit(interaction_harness())
            finish.set()
        assert seen == ["replacement", "original"]

    async def test_reregistering_a_handle_does_not_bind_it_to_itself(self) -> None:
        router = Router[discord.Client]()
        seen: list[str] = []

        @router.route("edit")
        async def edit(interaction: discord.Interaction[discord.Client]) -> None:
            seen.append("edit")

        assert router.add(edit.route, edit) is edit
        await edit(interaction_harness())
        assert seen == ["edit"]

    async def test_reload_replaces_parameter_filter_with_handler(self) -> None:
        group = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        seen: list[int] = []

        @group.route("{build_id:int}:{unused}")
        async def edit(interaction: discord.Interaction[discord.Client], **params: object) -> None:
            pytest.fail("original handler was called")

        router = Router(namespace=group, on_gone=_noop)

        async def replacement(interaction: discord.Interaction[discord.Client], build_id: int) -> None:
            seen.append(build_id)

        group.add(edit.route, replacement)
        await router.dispatch(interaction_harness(), edit.id(build_id=5, unused="ignored"))
        assert seen == [5]

    async def test_button_and_select_keep_independent_handles_for_one_identity(self) -> None:
        group = squid_ui.ext.discord.routing.RouteGroup[discord.Client]("r")
        seen: list[str] = []

        @group.route("edit")
        async def button(interaction: discord.Interaction[discord.Client]) -> None:
            seen.append("button")

        @group.select("edit")
        async def select(interaction: discord.Interaction[discord.Client], values: tuple[str, ...]) -> None:
            seen.extend(values)

        assert button is not select
        assert button.route is select.route
        await button(interaction_harness())
        await select(interaction_harness(), ("selected",))
        assert seen == ["button", "selected"]
