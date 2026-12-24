"""Time planning (best of ten) and page turns. Run with uv run scripts/benchmarks/region_pagination.py."""

from dataclasses import replace
from time import perf_counter

import squid_ui as ui
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.pagination.navigation import default_nav
from squid_ui.planning.target import AdapterProfile
from squid_ui.presentation_state import PresentationState


def region(key: str, count: int) -> ui.semantic.Paginated:
    return ui.paginated(*(ui.paragraph("x" * 80, key=str(i)) for i in range(count)), key=key, title=key)


def card(index: int) -> ui.semantic.Section:
    return ui.section(ui.paragraph("x" * 120), title=f"Build {index}", key=str(index))


def main() -> None:
    target = components_v2_target(AdapterProfile(DiscordAdapter, "benchmark", ">=1"))
    r = OccurrenceId(("root", "r"))
    outer = OccurrenceId(("root", "outer"))
    inner = OccurrenceId(("root", "outer", "r"))
    scenarios = (
        ("many-items", region("r", 100), {r: tuple(range(10, 101, 10))}),
        (
            "nested",
            ui.paginated(region("r", 20), ui.paragraph("tail", key="tail"), key="outer", title="Outer"),
            {outer: (1, 2), inner: (5, 10, 15, 20)},
        ),
        ("competing-limits", region("r", 12), {}),
        (
            "packed-cards",
            ui.stack(ui.heading("Catalogue"), ui.paginated(*map(card, range(60)), key="r", title="Builds")),
            {},
        ),
        (
            "two-pagers",
            ui.stack(
                ui.paginated(*map(card, range(30)), key="r", title="Builds"),
                ui.paginated(*map(card, range(30)), key="s", title="Records"),
            ),
            {},
        ),
        ("long-text", ui.paginated(ui.paragraph("word " * 1500, key="text"), key="r", title="Text"), {}),
    )
    print("scenario,plan_ms,turn_ms,work,completion")
    for name, document, partitions in scenarios:
        effective = (
            replace(target, limits=V2Limits(total_components=8, total_text=800))
            if name == "competing-limits"
            else target
        )
        options = CompositionOptions(automatic=True, partitions=partitions, work_limit=50_000)
        session = PresentationState()
        samples = []
        for _ in range(10):
            start = perf_counter()
            plan(document, target=effective, composition=options, nav=default_nav)
            samples.append((perf_counter() - start) * 1000)
        result = plan(document, target=effective, composition=options, session=session, nav=default_nav)
        session.apply_updates(result.session_updates)
        assert result.certificate is ui.planning.CertificateScope.FAMILY
        start = perf_counter()
        for index in range(50):
            options = replace(
                options,
                pages={region.identity: index % region.pages for region in result.report.regions},
            )
            turn = plan(document, target=effective, composition=options, session=session, nav=default_nav)
            assert turn.metrics.work_used == turn.metrics.target_evaluations == 0
        turn_ms = (perf_counter() - start) * 1000 / 50
        assert result.report.search is not None
        print(f"{name},{min(samples):.2f},{turn_ms:.2f},{result.metrics.work_used},{result.report.search.completion}")


if __name__ == "__main__":
    main()
