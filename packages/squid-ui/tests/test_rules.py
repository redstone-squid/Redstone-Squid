"""Rules restyle nodes in a scope without changing the code that built them."""

from dataclasses import replace

import pytest

import squid_ui as ui
from squid_ui.authoring.semantic import Stack
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning.explain import explain
from squid_ui.planning.request import PlanRequest
from squid_ui.planning.spread import plan_spread
from squid_ui.planning.target import AdapterProfile
from squid_ui.selectors import select

V2 = components_v2_target(AdapterProfile(DiscordAdapter, "rules.discord", ">=1"))


def request(components: int) -> PlanRequest:
    return PlanRequest(target=replace(V2, limits=replace(V2.limits, total_components=components)))


def card(index: int, lines: int = 3) -> Stack:
    return ui.stack(*(ui.paragraph(f"{index}.{line}", key=f"line{line}") for line in range(lines)), key=f"card{index}")


def compact(stack: Stack) -> ui.Offered:
    text = ui.text.Text.join("\n", (line.content for line in stack.children if isinstance(line, ui.semantic.Paragraph)))
    return ui.offered(ui.paragraph(text, key="compact"), fidelity=ui.presentations.equivalent())


CARDS = select(Stack).where(lambda stack: (stack.key or "").startswith("card"))
COMPACT = ui.offer(CARDS)(compact)


def forms(result: ui.planning.PlanResult) -> list[str]:
    return [key for identity, key in result.report.selected_offers if str(identity.path[-1]).startswith("card")]


@pytest.mark.parametrize(("components", "expected"), [(9, ["original"] * 3), (7, ["compact", "original", "original"])])
def test_offered_forms_are_used_only_under_pressure(components: int, expected: list[str]) -> None:
    cards = ui.styled(COMPACT, *(card(index) for index in range(3)))

    result = ui.planning.plan(cards, target=request(components).target)

    assert sorted(forms(result)) == expected
    assert {name for _, name in result.report.selected_rules} == {"compact"} & set(expected)


def test_spreads_and_explanations_apply_rules_before_taking_the_document_apart() -> None:
    blocks = ui.styled(COMPACT, *(card(index, lines=6) for index in range(4)))
    spread = plan_spread(blocks, request(2), max_messages=2)

    assert [forms(message) for message in spread.messages] == [["compact"] * 2] * 2
    assert all(message.report.rules for message in spread.messages)
    assert "compact" in str(explain(ui.styled(COMPACT, card(0)), request(1)))


def test_a_form_must_keep_controls_and_names_its_rule_when_it_does_not() -> None:
    @ui.offer(select(Stack).key("panel"))
    def bare(_: Stack) -> ui.Offered:
        return ui.offered(ui.paragraph("Panel"), fidelity=ui.presentations.equivalent())

    async def press(_: ui.PressEvent) -> None: ...

    panel = ui.stack("Panel", ui.action_row(ui.action("Go", press, key="go")), key="panel")
    with pytest.raises(LayoutInvariantError, match="'bare'"):
        ui.planning.plan(ui.styled(bare, panel), target=V2)


def test_show_replaces_once_and_offers_see_the_result() -> None:
    @ui.show(select(ui.semantic.Paragraph))
    def framed(line: ui.semantic.Paragraph) -> ui.Renderable:
        return replace(line, content=ui.text.Text(t"[{line.content}]"))

    result = ui.planning.plan(ui.styled(COMPACT, framed, card(0)), target=request(1).target)

    assert "[0.0]\n[0.1]\n[0.2]" in str(result.scene.body).replace("\\n", "\n").replace("\\", "")
    assert [use.rule for use in result.report.rules] == ["framed"] * 3 + ["compact"]


def test_show_must_not_change_what_a_control_does() -> None:
    async def press(_: ui.PressEvent) -> None: ...

    async def other(_: ui.PressEvent) -> None: ...

    actions = ui.action_row(ui.action("Go", press, key="go"))

    @ui.show(select(ui.semantic.ActionRow))
    def relabel(row: ui.semantic.ActionRow) -> ui.Renderable:
        return ui.action_row(ui.action("Start", press, key="go"))

    @ui.show(select(ui.semantic.ActionRow))
    def rewire(row: ui.semantic.ActionRow) -> ui.Renderable:
        return ui.action_row(ui.action("Go", other, key="go"))

    assert "go" in ui.planning.plan(ui.styled(relabel, actions), target=V2).bindings
    with pytest.raises(LayoutInvariantError, match="'rewire' changed the behavior of 'go'"):
        ui.planning.plan(ui.styled(rewire, actions), target=V2)


def test_defaults_fill_only_arguments_the_author_left_out() -> None:
    entries = [f"entry {index}" for index in range(6)]
    document = ui.styled(
        ui.defaults(ui.semantic.List, page_size=2),
        ui.bullets(*entries, key="unset"),
        ui.bullets(*entries, key="explicit", page_size=None),
        ui.styled(ui.defaults(ui.semantic.List, page_size=3), ui.bullets(*entries, key="inner")),
    )

    regions = ui.planning.plan(document, target=V2).report.regions

    assert {region.key: region.pages for region in regions} == {"unset": 3, "explicit": 1, "inner": 2}
    with pytest.raises(TypeError, match="page_size"):
        ui.defaults(ui.semantic.List, ordered=True)


def test_text_rules_style_visible_prose() -> None:
    name = "ca"
    content = ui.md(t"A {name}t, a `cat`, a [cat](https://example.com/cat), **a cat** and a *cat*.")
    document = ui.styled(ui.show_text(r"\bcat\b"), ui.paragraph(content), ui.heading("cat"))

    drawn = str(ui.planning.plan(document, target=V2).scene.body)

    assert "A **cat**, a `cat`, a [cat](https://example.com/cat), **a cat** and a ***cat***." in drawn
    assert drawn.count("**cat**") == 2
