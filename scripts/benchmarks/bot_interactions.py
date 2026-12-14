"""Measure local Discord interactions with fixture services. Run as python -m scripts.benchmarks.bot_interactions."""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from statistics import median
from time import perf_counter
from unittest.mock import AsyncMock

from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.builds.application.queries import CatalogueBuildRow
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Door
from squid.core.pagination import Page
from squid.core.reports.domain import ReportKind
from squid_ui.ext.discord.testing import stage
from tests.support.build_editor import BuildEditor
from tests.unit.bot.catalogue.test_build_browse_state import _screen as catalogue
from tests.unit.bot.catalogue.test_report_inbox import _group, _report
from tests.unit.bot.catalogue.test_report_inbox import _screen as inbox


@contextmanager
def timed(samples: dict[str, list[float]], label: str) -> Iterator[None]:
    start = perf_counter()
    yield
    samples[label].append((perf_counter() - start) * 1000)


@asynccontextmanager
async def opened(screen, samples: dict[str, list[float]], label: str) -> AsyncIterator:
    async with AsyncExitStack() as stack:
        with timed(samples, label):
            ui = await stack.enter_async_context(stage(screen))
        yield ui


async def run() -> None:
    samples: dict[str, list[float]] = defaultdict(list)
    for _ in range(12):
        door = Door(id=1, submission_status=BuildStatus.APPROVED, submitter_account_id=1, version_spec="1.20")
        screen = BuildEditor(door).screen
        await screen.projection.reload()
        async with opened(screen, samples, "open editor") as ui:
            with timed(samples, "open location form"):
                form = await ui.press("links_location.edit", expect="form")
            with timed(samples, "submit location"):
                await form.submit({"server_ip": "example.org"})
            assert screen.workspace.changes()
            with timed(samples, "review edits"):
                await ui.press("review")
            with timed(samples, "back to editor"):
                await ui.press("unconfirm")
            assert ui.is_visible("review")

        for size in (1, 8, 15):
            browser = catalogue(initial_id=None)
            items = tuple(
                CatalogueBuildRow.from_build(
                    Door(id=7 + index, submission_status=BuildStatus.APPROVED, submitter_account_id=3)
                )
                for index in range(size)
            )
            listing = browser._client.current_application().build_queries.list_catalogue_rows
            assert isinstance(listing, AsyncMock)
            listing.return_value = Page(items=items, total=size, next=None, prev=None)
            async with opened(browser, samples, f"open catalogue ({size})") as ui:
                with timed(samples, f"select build ({size})"):
                    await ui.select("builds.open", ["7"])
                with timed(samples, f"back to catalogue ({size})"):
                    await ui.press("builds.back")
                assert ui.is_visible("builds.open")

        reports, _service = inbox(
            *(_group(kind, _report(kind)) for kind in (ReportKind.INVALID, ReportKind.INCORRECT_DATA))
        )
        await reports._load()
        async with opened(reports, samples, "open report inbox") as ui:
            with timed(samples, "next report"):
                await ui.press("next")
            assert ui.has_text("Incorrect data")

    print("interaction,median_ms")
    for label, times in samples.items():
        print(f"{label},{median(times[1:]):.2f}")


if __name__ == "__main__":
    with current_acting_context.set(ActingContext.direct(UserActor(discord_user_id=1))):
        asyncio.run(run())
