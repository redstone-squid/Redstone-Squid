"""Rowed choices keep their rows across pages and expose only visible choices."""

from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.target import AdapterProfile, Target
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


async def untouched(event: ui.ChoiceEvent) -> None:
    pytest.fail("planning called a choice handler")


def board(*rows: tuple[str, ...], available: bool = True) -> ui.semantic.Choices:
    return ui.choices(
        *(
            ui.choice_row(*(ui.choice(f"Seat {key}", key=key, available=available) for key in row), label=f"R{index}")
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
