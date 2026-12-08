"""Incremental fingerprints skip immutable subtrees without retaining live owners."""

import gc
import weakref
from dataclasses import dataclass, field
from unittest.mock import patch

import squid_ui as sl
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.planning import PartitionHintCache, plan
from squid_ui.planning.composition import WorkBudget
from squid_ui.planning.identity import FingerprintCache, planning_fingerprints, stable_fingerprint


@dataclass(frozen=True, slots=True)
class Branch:
    values: tuple[object, ...]


def test_changed_leaf_reuses_unchanged_subtrees() -> None:
    unchanged = Branch(tuple(Branch((f"item-{index}", index)) for index in range(100)))
    cache = FingerprintCache()
    stable_fingerprint((unchanged, "before"), cache=cache)
    work = []
    updated = (unchanged, "after")
    assert stable_fingerprint(updated, cache=cache, consume=lambda: work.append(None)) == stable_fingerprint(updated)
    assert len(work) == 3  # Root, retained branch, and edited leaf.
    assert cache.snapshot().hits > 0


def test_planning_fingerprints_preserve_keys_and_charge_one_partition_walk() -> None:
    values = ["first"]
    document = Branch((values, Branch(("unchanged",))))
    settings = Branch(("layout",))
    cache = FingerprintCache()
    reference_cache = FingerprintCache()
    for value in ("first", "edited"):
        values[0] = value
        work = WorkBudget(1000)
        reference_work = WorkBudget(1000)
        expected_partition = stable_fingerprint(
            (document, settings), consume=reference_work.consume, cache=reference_cache
        )
        assert planning_fingerprints(document, settings, consume=work.consume, cache=cache) == (
            stable_fingerprint((document,)),
            expected_partition,
        )
        assert work.spent == reference_work.spent


def test_mutable_descendants_are_rehashed() -> None:
    values = ["before"]
    root = Branch((values,))
    cache = FingerprintCache()
    before = stable_fingerprint((root,), cache=cache)
    values[0] = "after"
    after = stable_fingerprint((root,), cache=cache)
    assert after != before
    assert after == stable_fingerprint((root,))


def test_callbacks_and_omitted_fields_do_not_keep_receivers_alive() -> None:
    class Receiver:
        def handle(self) -> None:
            pass

    @dataclass(frozen=True, slots=True)
    class Omitted:
        value: object = field(metadata={"stable_identity": False})

    receiver = Receiver()
    reference = weakref.ref(receiver)
    cache = FingerprintCache()
    stable_fingerprint((Branch((receiver.handle,)), Omitted(receiver)), cache=cache)
    del receiver
    gc.collect()
    assert reference() is None


def test_fingerprints_obey_both_memory_bounds_and_clear() -> None:
    cache = FingerprintCache(capacity=5, max_bytes=1600)
    for index in range(30):
        value = (Branch((str(index) * 100,)),)
        assert stable_fingerprint(value, cache=cache) == stable_fingerprint(value)
        assert cache.snapshot().entries <= 5
        assert cache.snapshot().retained_bytes <= 1600
    assert cache.snapshot().evictions > 0
    cache.clear()
    assert cache.snapshot().entries == cache.snapshot().retained_bytes == 0


def test_only_searches_with_regions_fingerprint_partition_hints() -> None:
    cache = PartitionHintCache()
    paged = sl.paginated(sl.paragraph("Page"), key="pages")
    plan(paged, target=DISCORD_V2_DPY27, cache=cache)
    with patch("squid_ui.planning.planner.planning_fingerprints", side_effect=AssertionError):
        flat = plan(sl.paragraph("Notice"), target=DISCORD_V2_DPY27, cache=cache)
    assert not flat.metrics.partition_hint
    assert len(cache) == 1
    assert plan(paged, target=DISCORD_V2_DPY27, cache=cache).metrics.partition_hint
