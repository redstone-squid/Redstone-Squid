from dataclasses import replace
from datetime import UTC, datetime

from squid.core.builds.application.queries import CreatorBuilds, PublicBuildSummary, PublicBuildTag
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.models import Door, Utility
from squid.core.catalogue.application.portfolio import Portfolio
from squid.core.records.domain import RecordCriterion, RecordFact
from squid.core.records.domain.holdings import BuildHoldings, Holding
from squid.core.versions.domain import MinecraftVersion, ReleaseRange


def test_portfolio_tracks_strict_improvements_within_each_edition_and_reconciles_replaced_titles() -> None:
    build = Door(
        submitter_account_id=1,
        submission_status=BuildStatus.APPROVED,
        door_width=2,
        door_height=2,
        orientation="Door",
        normal_opening_time=10,
    )
    build.id = 1
    base = replace(
        PublicBuildSummary.from_build(build),
        created_at=datetime(2023, 1, 1, tzinfo=UTC),
        timing_convention=TimingConvention.OLDEST,
    )
    later = replace(base, id=2, created_at=datetime(2024, 1, 1, tzinfo=UTC), timing_convention=TimingConvention.NEWEST)
    bedrock = MinecraftVersion("Bedrock", 1, 21, 0)
    builds = (
        later,
        base,
        replace(later, id=3, opening_time=11),
        replace(later, id=4, opening_time=2, opening_time_approximate=True),
        replace(later, id=5, opening_time=1, details_need_verification=True),
        replace(later, id=6, opening_time=7, version_ranges=(ReleaseRange(bedrock, bedrock),)),
    )
    title = Holding(
        7,
        base.catalogue_name,
        "Java",
        criterion=RecordCriterion.FASTEST,
        unrestricted_name=base.catalogue_name,
        category_name=base.catalogue_name,
    )
    former = replace(title, record_id=8)
    portfolio = Portfolio.of(
        CreatorBuilds(tuple(b.id for b in builds), (), ()),
        builds,
        {1: BuildHoldings(former=(title, former)), 2: BuildHoldings(held=(title,))},
    )
    opening = [b for b in portfolio.bests if b.measurement == RecordFact.OPENING]
    assert [(b.edition, [(p.build_id, p.value) for p in b.improvements]) for b in opening] == [
        (None, [(1, 12), (2, 10)]),
        ("Bedrock", [(6, 7)]),
    ]
    assert portfolio.current == (title,)
    assert portfolio.former == (former,)


def test_only_utilities_with_a_known_function_set_personal_bests() -> None:
    base = PublicBuildSummary.from_build(Utility(id=3, submission_status=BuildStatus.APPROVED, reported_volume=8))
    typed = replace(base, id=4, tags=(PublicBuildTag("crafting_bench", "Crafting Bench", None, None),))
    portfolio = Portfolio.of(CreatorBuilds((3, 4), (), ()), (base, typed), {})
    assert [best.improvements[0].build_id for best in portfolio.bests] == [4]
