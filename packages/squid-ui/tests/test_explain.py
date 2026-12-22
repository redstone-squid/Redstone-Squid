"""Explanations name the parts behind a failed fit or a less preferred form."""

import squid_ui as ui
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning.explain import Failure, FormOutcome, explain
from squid_ui.planning.request import PlanRequest
from squid_ui.planning.target import AdapterProfile

REQUEST = PlanRequest(target=components_v2_target(AdapterProfile(DiscordAdapter, "explain.discord", ">=1")))


def test_conflict_keeps_only_the_parts_that_cannot_share_a_message() -> None:
    long = [ui.section(ui.paragraph(name * 2_500), title=name, key=name) for name in ("a", "b")]
    conflict = explain([ui.paragraph("Intro"), long[0], ui.paragraph("Middle"), long[1]], REQUEST).conflict

    assert conflict is not None
    assert [part.name for part in conflict.parts] == ["section a", "section b"]
    assert conflict.failure is Failure.INFEASIBLE and conflict.minimal
    assert [(item.limit, item.capacity) for item in conflict.overflows] == [("display_text", 4_000)]


def test_forms_report_what_the_preferred_one_would_cost_or_break() -> None:
    def links(first: int) -> ui.LayoutNode:
        return ui.fields(
            ui.field("Images", "i" * first, key="images", fallbacks=("9 images",)),
            ui.field("Videos", "v" * 3_000, key="videos", fallbacks=("9 videos",)),
        )

    (traded,) = explain(links(3_000), REQUEST).forms
    assert traded.outcome is FormOutcome.TRADED
    assert {traded.part.name, *(change.part.name for change in traded.changes)} == {"field images", "field videos"}

    (blocked,) = explain(links(5_000), REQUEST, part="images").forms
    assert blocked.outcome is FormOutcome.BLOCKED
    assert blocked.conflict is not None and blocked.conflict.parts == (blocked.part,)
