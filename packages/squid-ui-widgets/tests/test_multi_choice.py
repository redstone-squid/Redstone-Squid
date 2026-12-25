"""Cross-page selection with explicit Apply and immediate commit modes."""

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui import testing as engine
from squid_ui.authoring.semantic import Action, Choices
from squid_ui.content.text import NEUTRAL, Text, TextLike
from squid_ui.routing import RouteRef
from squid_ui.selectors import index_tree, query, select
from squid_ui_widgets import testing as wt


def _options(prefix: str, count: int) -> tuple[ui.semantic.Choice, ...]:
    return tuple(ui.choice(f"{prefix} {index}", key=f"{prefix}-{index}") for index in range(count))


async def test_window_merge_preserves_staging_from_other_pages() -> None:
    panel = widgets.MultiChoice(
        "Roles",
        (widgets.MultiChoiceGroup("members", "Members", _options("member", 30)),),
        key="roles",
        maximum=10,
    ).build_component()
    harness = wt.driving(panel)

    await harness.choose("roles.members.select", "member-0", "member-1")
    await harness.press("roles.members.next")
    await harness.choose("roles.members.select", "member-25", "member-26")

    assert harness.state.staged == ("member-0", "member-1", "member-25", "member-26")


def test_exclusive_group_pick_clears_its_rivals_symmetrically() -> None:
    pattern = widgets.MultiChoice(
        "Access",
        (
            widgets.MultiChoiceGroup("roles", "Roles", _options("role", 2), exclusive_with=("everyone",)),
            widgets.MultiChoiceGroup("everyone", "Everyone", _options("all", 1)),
        ),
    )
    state = pattern.transition(pattern.initial_state, "select:roles", values=("role-0", "role-1"))
    state = pattern.transition(state, "select:everyone", values=("all-0",))
    assert state.staged == ("all-0",)

    state = pattern.transition(state, "select:roles", values=("role-1",))
    assert state.staged == ("role-1",)


def test_cardinality_violation_blocks_apply_and_reduces_other_window_capacity() -> None:
    pattern = widgets.MultiChoice(
        "Roles",
        (
            widgets.MultiChoiceGroup("left", "Left", _options("left", 4)),
            widgets.MultiChoiceGroup("right", "Right", _options("right", 4)),
        ),
        maximum=3,
    )
    invalid = widgets.MultiChoiceState(("left-0", "left-1", "right-0", "right-1"))
    component = pattern.build_component(initial=invalid)
    apply = query(engine.render_index(component), select(Action).key("choices.apply")).one().node
    assert not apply.available
    assert _english(pattern.errors(invalid)) == ("Select no more than 3 options.",)

    staged_elsewhere = widgets.MultiChoiceState(("right-0", "right-1"))
    tree = engine.render_index(pattern.build_component(initial=staged_elsewhere))
    left = query(tree, select(Choices).key("choices.left.select")).one().node
    assert left.maximum == 1


async def test_apply_commits_and_dispatches_exactly_once() -> None:
    commits: list[tuple[str, ...]] = []

    async def applied(_event: widgets.TransitionEvent[widgets.MultiChoiceState], values: tuple[str, ...]) -> None:
        commits.append(values)

    panel = widgets.MultiChoice(
        "Roles",
        (widgets.MultiChoiceGroup("roles", "Roles", _options("role", 3)),),
        minimum=1,
    ).build_component(on_commit=applied)
    harness = wt.driving(panel)

    await harness.choose("choices.roles.select", "role-1")
    await harness.press("choices.apply")

    assert harness.state.committed == ("role-1",)
    assert commits == [("role-1",)], "applying twice would append a second entry"
    assert not harness.control("choices.apply").available, "nothing left to apply"


def test_router_shell_encodes_page_and_apply_state_and_uses_input_for_selection() -> None:
    pattern = widgets.MultiChoice(
        "Roles",
        (widgets.MultiChoiceGroup("roles", "Roles", _options("role", 30)),),
        maximum=5,
    )
    routes: list[widgets.TransitionRoute[widgets.MultiChoiceState]] = []

    def route(request: widgets.TransitionRoute[widgets.MultiChoiceState]) -> RouteRef:
        routes.append(request)
        return RouteRef(f"pick:{len(routes)}")

    rendered = widgets.RouteDriver(route).render(pattern, pattern.initial_state)
    assert query(index_tree(rendered), "Choices").exists()
    selection = next(request for request in routes if request.action.startswith("select_window:roles:"))
    assert selection.phase == "input"

    next_page = next(request for request in routes if request.action == "page:roles:next")
    assert next_page.state.pages == (("roles", 1),)
    staged = widgets.MultiChoiceState(("role-0",), (), ())
    routes.clear()
    rendered = widgets.RouteDriver(route).render(pattern, staged)
    assert query(index_tree(rendered), 'Action[key="choices.apply"]').exists()
    apply = next(request for request in routes if request.action == "apply")
    assert apply == widgets.TransitionRoute("apply", widgets.MultiChoiceState(("role-0",), ("role-0",), ()), "next")


def test_immediate_modal_submission_commits_in_one_transition() -> None:
    pattern = widgets.MultiChoice(
        "Roles",
        (widgets.MultiChoiceGroup("roles", "Roles", _options("role", 3)),),
        commit=widgets.CommitMode.IMMEDIATE,
    )

    state = pattern.transition(pattern.initial_state, "modal", submitted={"selection": ("role-2",)})

    assert state.staged == state.committed == ("role-2",)


def _english(messages: tuple[TextLike, ...]) -> tuple[str, ...]:
    """Resolve validation messages to their English text."""
    return tuple(Text(message).document(NEUTRAL).content for message in messages)


def test_out_of_window_values_cannot_clear_a_staged_selection() -> None:
    pattern = widgets.MultiChoice(
        "Roles", (widgets.MultiChoiceGroup("roles", "Roles", _options("role", 3)),), window_size=2
    )
    state = widgets.MultiChoiceState(("role-0",))
    assert pattern.transition(state, "select:roles", values=("role-2",)) == state
