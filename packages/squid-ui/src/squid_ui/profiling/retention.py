"""Select completed traces for bounded inspection queues."""

from collections import deque
from collections.abc import Callable

from squid_ui.profiling.model import RuntimeTrace, TraceStatus
from squid_ui.profiling.scopes import MutableTrace


class TraceRetention:
    """Sample ordinary successes and always consider slow, failed and late traces."""

    def __init__(
        self,
        *,
        recent: int,
        slow: int,
        failed: int,
        deadline_misses: int,
        slow_threshold: float,
        sample_rate: float,
        sample_source: Callable[[], float],
    ) -> None:
        self.recent: deque[RuntimeTrace] = deque(maxlen=recent)
        self.slow: deque[RuntimeTrace] = deque(maxlen=slow)
        self.failed: deque[RuntimeTrace] = deque(maxlen=failed)
        self.deadline_misses: deque[RuntimeTrace] = deque(maxlen=deadline_misses)
        self._slow_threshold = slow_threshold
        self._sample_rate = sample_rate
        self._sample_source = sample_source
        self.sampled_out = self.dropped_traces = self.evicted = 0

    def clear(self) -> None:
        self.recent.clear()
        self.slow.clear()
        self.failed.clear()
        self.deadline_misses.clear()
        self.sampled_out = self.dropped_traces = self.evicted = 0

    def record(self, trace: MutableTrace, origin: float) -> None:
        assert trace.result is not None
        targets: list[deque[RuntimeTrace]] = []
        if trace.result.status is not TraceStatus.COMPLETED:
            targets.append(self.failed)
        if trace.duration >= self._slow_threshold:
            targets.append(self.slow)
        if trace.deadline_missed:
            targets.append(self.deadline_misses)
        if not targets:
            if self._sample_rate == 0 or (self._sample_rate < 1 and self._sample_source() >= self._sample_rate):
                self.sampled_out += 1
                return
            targets.append(self.recent)

        frozen = None
        for target in targets:
            if target.maxlen == 0:
                continue
            if frozen is None:
                frozen = trace.freeze(origin)
            if len(target) == target.maxlen:
                self.evicted += 1
            target.append(frozen)
        if frozen is None:
            self.dropped_traces += 1
