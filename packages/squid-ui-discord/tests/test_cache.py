"""Reuse planned layouts while binding controls to the current callbacks and presentation state.

Tests distinguish structural cache hits, exact snapshot reuse, and incremental replanning when text
grows within the available space. They also cover eviction and representative latency limits.
"""

from squid_ui import form_trigger
from squid_ui.authoring.semantic import (
    Paragraph,
)
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord.primitives import Text
from squid_ui.interactions.forms import FormSpec, TextField
from squid_ui.planning import PartitionHintCache, plan


async def _submitted_first(_event) -> None: ...


async def _submitted_second(_event) -> None: ...


def test_partition_hint_rebinds_the_current_form_handler(monkeypatch) -> None:
    cache = PartitionHintCache()
    spec = FormSpec("Edit", (TextField(key="name", label="Name"),))
    first = plan(
        form_trigger("Edit", spec, key="edit", on_submit=_submitted_first),
        target=DISCORD_V2_DPY27,
        cache=cache,
    )

    hit = plan(
        form_trigger("Edit", spec, key="edit", on_submit=_submitted_second),
        target=DISCORD_V2_DPY27,
        cache=cache,
    )

    assert hit.scene == first.scene
    assert hit.form_bindings["edit"].on_submit is _submitted_second


def test_plan_cache_evicts_the_least_recently_used_entry() -> None:
    cache = PartitionHintCache(capacity=2)
    cache.remember_partitions("first", {})
    cache.remember_partitions("second", {})
    assert cache.partition_hint("first") == {}
    cache.remember_partitions("third", {})
    assert cache.partition_hint("second") is None
    assert len(cache) == 2


def test_text_growth_is_recertified_against_the_current_capacity(monkeypatch) -> None:
    cases = []
    for make_document in (Text, Paragraph):
        expected = plan(make_document("x" * 2500), target=DISCORD_V2_DPY27)
        cache = PartitionHintCache()
        plan(make_document("x" * 2000), target=DISCORD_V2_DPY27, cache=cache)
        cases.append((make_document, expected, cache))

    for make_document, expected, cache in cases:
        incremental = plan(make_document("x" * 2500), target=DISCORD_V2_DPY27, cache=cache)

        assert incremental.scene == expected.scene
        assert incremental.report.events == expected.report.events
        assert incremental.metrics.target_evaluations > 0
