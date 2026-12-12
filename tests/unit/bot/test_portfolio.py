from datetime import UTC, datetime
from uuid import UUID

import squid_ui.ext.discord as sd
from squid.bot.accounts.creator_page import CreditedNamePage
from squid.bot.accounts.portfolio import PortfolioScreen, Specialists
from squid.core.accounts.domain.models import CreditedNameOwner
from squid.core.builds.application.queries import CreatorBuilds, CreatorCollaborator, CreatorYear, Specialist
from squid.core.catalogue.application.portfolio import Milestone, PersonalBest, Portfolio
from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading
from squid.core.records.domain import RecordCriterion, RecordFact
from squid.core.records.domain.build_records import BuildTitle


async def test_portfolio_switches_sections_and_keeps_history_reachable() -> None:
    submitted = datetime(2024, 1, 1, tzinfo=UTC)
    titles = tuple(
        BuildTitle(
            index,
            CatalogueName(FormalHeading(f"Smallest {index}x{index} Door", None), f"Smallest {index}x{index} Door"),
            RecordCriterion.SMALLEST,
            "Java",
        )
        for index in range(1, 16)
    )
    builds = CreatorBuilds(
        (1, 2, 3), (CreatorYear(2023, 1), CreatorYear(2024, 2)), (CreatorCollaborator("Ada", UUID(int=7), 2),)
    )
    points = (Milestone(1, submitted.replace(year=2023), 128), Milestone(2, submitted, 92))
    best = PersonalBest("2x2 Door", "Java", RecordFact.FIXED_VOLUME, points)
    screen = PortfolioScreen("Alex", Portfolio(builds, (best,), titles[:8], titles[8:]), "creator:Alex")
    async with sd.testing.stage(screen, user_id=42) as ui:
        assert ui.has_text("128 blocks → 2024 · 92 blocks")
        await ui.press("current")
        assert ui.has_text("Smallest 1x1 Door")
        await ui.press("former")
        assert ui.has_text("Smallest 9x9 Door")
        await ui.press("people")
        assert ui.has_text("Ada")
        await ui.press("best")
        assert ui.has_text("2x2 Door")


async def test_credit_owners_and_specialists_remain_reachable_beyond_one_menu() -> None:
    people = tuple(CreditedNameOwner(UUID(int=i), f"Alex {i}", None, 1) for i in range(1, 27))
    async with sd.testing.stage(CreditedNamePage(4, "Alex", people), user_id=42) as ui:
        assert ui.has_text("Credited as Alex")
        await ui.press(selector='Button[label="Next"]')
        assert ui.control("owners").payload["options"][0]["label"] == "Alex 26"
    screen = Specialists()
    screen.people = tuple(Specialist(p.name, p.account_id, None, p.build_count) for p in people)
    async with sd.testing.stage(screen, user_id=42) as ui:
        assert ui.has_text("Alex 1 · 1 build")
        await ui.press(selector='Button[label="Next"]')
        assert ui.has_text("Alex 6 · 1 build")
