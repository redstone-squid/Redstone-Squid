"""Exercise real child cleanup and the JSON boundary, not just mocked timeouts."""

import os
import sys
from pathlib import Path

import anyio
import pytest

from squid.core.door_ranges.application.analysis import DoorRangeQuery, analyze_door_widths
from squid.core.door_ranges.infrastructure.analyzer import SubprocessRangeAnalyzer
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from tests.unit.records.application.test_expansion_regions import branch, family, fixed

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Workers require POSIX resource limits.")
QUERY = DoorRangeQuery(height=3)


async def test_worker_round_trip_preserves_rounded_families_and_fixed_exceptions() -> None:
    sources = (family(branch(volume="ceil(3n/2)+20")), fixed(9999))
    result = await SubprocessRangeAnalyzer().analyze(sources, QUERY)
    assert result == analyze_door_widths(sources, height=3)
    assert result.analysis.status is RegionAnalysisStatus.EXACT


async def test_candidate_limit_returns_no_awards() -> None:
    result = await SubprocessRangeAnalyzer().analyze(tuple(family(build_id=i) for i in range(33)), QUERY)
    assert result.analysis.status is RegionAnalysisStatus.LIMIT_EXCEEDED
    assert not result.analysis.regions


def sleeping_child(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    code = f"import os,time; open({str(path)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    monkeypatch.setattr(SubprocessRangeAnalyzer, "_command", lambda _: (sys.executable, "-c", code))


def assert_reaped(path: Path) -> None:
    pid = int(path.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_cancellation_terminates_and_reaps_child(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "pid"
    sleeping_child(monkeypatch, path)
    cancelled = anyio.Event()

    async def run() -> None:
        try:
            await SubprocessRangeAnalyzer().analyze((), QUERY)
        except anyio.get_cancelled_exc_class():
            cancelled.set()
            raise

    with anyio.fail_after(5):
        async with anyio.create_task_group() as group:
            group.start_soon(run)
            while not path.exists():
                await anyio.sleep(0.01)
            group.cancel_scope.cancel()
    assert cancelled.is_set()
    assert_reaped(path)
