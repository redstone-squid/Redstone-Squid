"""Opt-in pytest profile of test call time and line coverage within a selection."""

import json
import shlex
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from heapq import nlargest
from operator import itemgetter
from pathlib import Path
from time import perf_counter

import pytest
from coverage import Coverage

PROFILE = Path(__file__).resolve().parents[1] / ".cache/health/test-profile.json"


def print_profile() -> None:
    if not PROFILE.exists():
        print("No test sample yet. Run just profile <test path>.")
        return
    sample = json.loads(PROFILE.read_text())
    print(f"Slowest test calls · {sample['count']} sampled · {sample['date']} · {sample['scope']}")
    print("Call times include tracing and exclude fixture setup and teardown. Line counts compare this sample only.")
    for row in sample["slowest"]:
        print(f"  {row['ms']:8.2f} ms  {row['unique']:5}/{row['total']:<5} unique/total  {row['test']}")


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("numprocesses", default=None):
        message = "Profiling collects coverage in one process. Omit -n."
        raise pytest.UsageError(message)
    config.pluginmanager.register(_Profile())


class _Profile:
    def __init__(self) -> None:
        self.coverage = Coverage(data_file=None, config_file=False, include=["squid/*", "packages/*/src/*"])
        # The default sys.monitoring tracer cannot separate tests by context.
        self.coverage.set_option("run:core", "ctrace")
        self.elapsed: dict[str, float] = {}

    def pytest_sessionstart(self) -> None:
        self.coverage.start()

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Iterator[None]:
        self.coverage.switch_context(item.nodeid)
        try:
            start = perf_counter()
            yield
            self.elapsed[item.nodeid] = (perf_counter() - start) * 1000
        finally:
            self.coverage.switch_context("")

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        self.coverage.stop()
        if exitstatus or not self.elapsed:
            return

        total: Counter[str] = Counter()
        unique: Counter[str] = Counter()
        data = self.coverage.get_data()
        for filename in data.measured_files():
            for contexts in data.contexts_by_lineno(filename).values():
                tests = self.elapsed.keys() & contexts
                total.update(tests)
                if len(tests) == 1:
                    unique.update(tests)

        selection = list(session.config.args)
        for option in ("-k", "-m"):
            if value := session.config.getoption(option):
                selection.extend((option, value))
        sample = {
            "date": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "scope": shlex.join(selection),
            "count": len(self.elapsed),
            "slowest": [
                {"test": key, "ms": ms, "unique": unique[key], "total": total[key]}
                for key, ms in nlargest(5, self.elapsed.items(), key=itemgetter(1))
            ],
        }
        PROFILE.parent.mkdir(parents=True, exist_ok=True)
        PROFILE.write_text(json.dumps(sample))
        print()
        print_profile()
