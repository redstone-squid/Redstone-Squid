"""Measure V2 text-choice frontier width, cold planning time, and peak Python memory."""

import tracemalloc
from dataclasses import replace
from time import perf_counter

import squid_ui as sl
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import AutomaticComposition, CompositionOptions, plan
from squid_ui.planning.target import AdapterProfile
from squid_ui.target_types import RenderTarget


class WholeCandidateRules(V2CompositionRules[RenderTarget]):
    """Use the ordinary search with identical V2 costs and offers."""


def main() -> None:
    base = components_v2_target(AdapterProfile(DiscordAdapter, "benchmark", "1"))
    plan(sl.paragraph("warm up imports"), target=base)
    print("siblings,search,completion,evaluations,peak_width,ms,peak_KiB")
    for count in (2, 4, 8, 16):
        target = replace(base, limits=V2Limits(total_text=6 * count))
        source = sl.paragraph("x" * 9, key="text")
        variants = tuple(
            sl.presentations.alternative(
                sl.paragraph("x" * size, key="text"),
                key=str(size),
                preference=rank,
                fidelity=sl.presentations.equivalent(),
            )
            for rank, size in enumerate((9, 6, 3))
        )
        document = sl.stack(
            *(sl.presentations.alternatives(*variants, content=source, key=str(i)) for i in range(count))
        )
        for rules in (V2CompositionRules(target.limits), WholeCandidateRules(target.limits)):
            composition = AutomaticComposition(rules, CompositionOptions(automatic=True, work_limit=200_000))
            start = perf_counter()
            result = plan(document, target=target, composition=composition)
            elapsed = (perf_counter() - start) * 1000
            tracemalloc.start()
            plan(document, target=target, composition=composition)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            search = result.report.search
            assert search is not None
            print(
                f"{count},{type(rules).__name__},{search.completion},{search.target_evaluations},"
                f"{max(search.text_flow_widths, default=0)},{elapsed:.2f},{peak / 1024:.1f}"
            )


if __name__ == "__main__":
    main()
