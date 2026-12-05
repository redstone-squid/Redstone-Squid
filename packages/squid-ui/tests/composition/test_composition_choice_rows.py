"""Rowed choices keep their rows across pages and expose only visible choices."""

from dataclasses import replace
from typing import Any

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.adapter import AdapterProfile
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.semantic_correspondence import check_alternative
from squid_ui.planning.target import Target
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation

DISCORD = AdapterProfile(DiscordAdapter, "choice-rows", "1")
SLACK = AdapterProfile(SlackAdapter, "choice-rows", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]
IDENTITY = OccurrenceId(("root", "board"))


async def untouched(event: sl.ChoiceEvent) -> None:
    pytest.fail("planning called a choice handler")


def board(*rows: tuple[str, ...], available: bool = True) -> sl.semantic.Choices:
    return sl.choices(
        *(
            sl.choice_row(*(sl.choice(f"Seat {key}", key=key, available=available) for key in row), label=f"R{index}")
            for index, row in enumerate(rows)
        ),
        key="board",
        on_change=untouched,
    )


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_button_pages_keep_whole_rows_and_publish_only_visible_choices(target: Target[Any, Any, Any, Any]) -> None:
    options = CompositionOptions(
        automatic=True, selections={IDENTITY: "choices.buttons"}, partitions={IDENTITY: (1, 2, 3)}
    )
    session = PresentationState()
    node = board(("0", "1"), ("2", "3"), ("4", "5"))
    result = plan(node, target=target, composition=options, session=session, strict=True)
    assert result.certificate is CertificateScope.FAMILY
    for index in range(3):
        page = result.for_page({IDENTITY: index})
        assert {key for key in page.bindings if key.startswith("board.")} == {
            f"board.{index * 2}",
            f"board.{index * 2 + 1}",
        }
    session.apply_updates(result.session_updates)
    repeated = plan(node, target=target, composition=options, session=session, strict=True)
    assert retained_allocation(repeated).identity == retained_allocation(result).identity


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_menu_pages_keep_unavailable_choices_as_context(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.choices(
        sl.choice_row(
            sl.choice("Closed zero", key="closed0", available=False),
            sl.choice("First", key="one"),
            sl.choice("Closed one", key="closed1", available=False),
            sl.choice("Second", key="two"),
            label="A",
        ),
        key="board",
        on_change=untouched,
    )
    result = plan(
        node,
        target=target,
        strict=True,
        composition=CompositionOptions(
            automatic=True, selections={IDENTITY: "choices.select"}, partitions={IDENTITY: (1, 2)}
        ),
    )
    assert result.certificate is CertificateScope.FAMILY
    first, second = (result.for_page({IDENTITY: index}) for index in range(2))
    # Discord escapes the brackets as markdown.
    first_wire, second_wire = (scene.Codec.dumps(page.scene).replace("\\\\", "") for page in (first, second))
    assert "[x] A · Closed zero" in first_wire and "[x] A · Closed one" in first_wire
    assert "A · First" in first_wire and "A · Second" in second_wire
    assert "Closed zero" not in second_wire and "Closed one" not in second_wire
    assert not first.report.events and not second.report.events


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_choices_without_available_options_have_no_menu_or_live_binding(target: Target[Any, Any, Any, Any]) -> None:
    result = plan(
        board(("closed",), available=False),
        target=target,
        composition=CompositionOptions(automatic=True, selections={IDENTITY: "choices.readonly"}),
    )
    assert "[x] R0 · Seat closed" in scene.Codec.dumps(result.scene).replace("\\\\", "")
    assert not result.bindings


def test_equivalent_presentation_preserves_rows_and_callbacks() -> None:
    source = board(("0", "1"), ("2", "3"))
    merged = board(("0", "1", "2", "3"))
    swapped = board(("0", "1"), ("3", "2"))
    for changed in (merged, swapped):
        choice = sl.presentations.alternative(changed, key="changed", fidelity=sl.presentations.equivalent())
        with pytest.raises(LayoutInvariantError, match="boundary"):
            check_alternative(sl.presentations.alternatives(choice, content=source, key="choice"), choice)

    async def changed_handler(event: sl.ChoiceEvent) -> None:
        pass

    choice = sl.presentations.alternative(
        replace(source, selection=sl.semantic.Controlled((), changed_handler)),
        key="changed",
        fidelity=sl.presentations.equivalent(),
    )
    with pytest.raises(LayoutInvariantError, match="interaction"):
        check_alternative(sl.presentations.alternatives(choice, content=source, key="choice"), choice)
