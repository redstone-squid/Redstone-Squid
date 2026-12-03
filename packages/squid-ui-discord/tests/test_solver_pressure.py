"""Authored text budgets and page breaks across regions containing several node types."""

import pytest

import squid_ui as sl
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.primitives import Paginate
from squid_ui.ext.discord.target import v2
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.composition_search import CompositionInfeasibleError
from squid_ui.planning.result import PlanResult
from tests.support.planning import retained_allocation


class TestBudgetContract:
    def test_minimum_must_not_exceed_preferred_size(self) -> None:
        with pytest.raises(ValueError, match="min must not exceed prefer"):
            sl.presentations.character_budget(sl.paragraph("body"), min=101, prefer=100)

    @pytest.mark.parametrize("values", [(-1, 1, 0), (0, -1, 0), (0, 1, -1)])
    def test_sizes_must_not_be_negative(self, values: tuple[int, int, int]) -> None:
        minimum, preferred, stretch = values
        with pytest.raises(ValueError, match="must not be negative"):
            sl.presentations.character_budget(sl.paragraph("body"), min=minimum, prefer=preferred, stretch=stretch)

    def test_collectively_unsatisfied_floors_raise(self) -> None:
        document = (
            sl.presentations.character_budget(sl.paragraph("a" * 100), min=80, prefer=100),
            sl.presentations.character_budget(sl.paragraph("b" * 100), min=80, prefer=100),
        )
        target = v2(limits=V2Limits(total_text=100))

        with pytest.raises(CompositionInfeasibleError):
            sl.planning.plan(document, target=target)

    def test_best_effort_permits_its_floor_to_breach(self) -> None:
        document = (
            sl.presentations.character_budget(sl.best_effort(sl.paragraph("a" * 100)), min=80, prefer=100),
            sl.best_effort(sl.presentations.character_budget(sl.paragraph("b" * 100), min=80, prefer=100)),
        )
        target = v2(limits=V2Limits(total_text=100))

        result = sl.planning.plan(document, target=target)

        assert result.certificate is CertificateScope.FAMILY
        assert any(event.message == "Shortening" for event in result.report.events)
        text = [node.content for node in result.scene.body.children if isinstance(node, discord_scene.Text)]
        assert len(text) == 2
        assert 90 <= sum(map(len, text)) <= 100


class TestPaginateBreakPreferences:
    def test_values_are_validated(self) -> None:
        with pytest.raises(ValueError, match="min_fill"):
            Paginate(min_fill=-1)
        with pytest.raises(ValueError, match="widows"):
            Paginate(widows=0)


class TestRegionPagination:
    @staticmethod
    def _texts(result: PlanResult[discord_scene.ComponentsV2]) -> list[str]:
        panel = result.scene.expect_body(discord_scene.ComponentsV2).children[0]
        assert isinstance(panel, discord_scene.Panel)
        return [child.content for child in panel.children if isinstance(child, discord_scene.Text)]

    def test_sugar_validates_its_region_contract(self) -> None:
        with pytest.raises(ValueError, match="key must not be empty"):
            sl.presentations.paginate_text(sl.paragraph("body"), key="", chars=100)
        with pytest.raises(ValueError, match="chars must be positive"):
            sl.presentations.paginate_text(sl.paragraph("body"), key="body", chars=0)
        with pytest.raises(ValueError, match="widows"):
            sl.presentations.paginate_text(sl.paragraph("body"), key="body", chars=100, widows=0)

    def test_break_annotations_are_transparent_without_a_paged_region(self) -> None:
        result = sl.planning.plan(
            sl.stack(sl.unbreakable(sl.paragraph("first")), sl.keep_with_next(sl.paragraph("second"))),
            target=DISCORD_V2_DPY27,
        )

        assert [
            child.content
            for child in result.scene.expect_body(discord_scene.ComponentsV2).children
            if isinstance(child, discord_scene.Text)
        ] == [
            "first",
            "second",
        ]

    def test_a_section_pages_heterogeneous_children(self) -> None:
        document = sl.presentations.paginate_text(
            sl.section(*(sl.paragraph(f"{index}: " + "x" * 30) for index in range(6)), title=sl.heading("Report")),
            key="report",
            chars=80,
        )

        first = sl.planning.plan(document, target=DISCORD_V2_DPY27)
        second = sl.planning.plan(
            document, target=DISCORD_V2_DPY27, positions={"report": sl.pages.PagePosition(page=1)}
        )

        assert first.scene.pagers[0].pages == 3
        assert self._texts(first)[:3] == ["## Report", "0: " + "x" * 30, "1: " + "x" * 30]
        assert self._texts(second)[:3] == ["## Report", "2: " + "x" * 30, "3: " + "x" * 30]
        assert first.scene.pagers[0].content_fingerprint == second.scene.pagers[0].content_fingerprint

    def test_keep_with_next_moves_a_heading_to_its_content(self) -> None:
        document = sl.presentations.paginate_text(
            sl.section(
                sl.paragraph("a" * 45),
                sl.keep_with_next(sl.heading("Next")),
                sl.paragraph("b" * 35),
            ),
            key="chapters",
            chars=50,
        )

        first = sl.planning.plan(document, target=DISCORD_V2_DPY27)
        second = sl.planning.plan(
            document, target=DISCORD_V2_DPY27, positions={"chapters": sl.pages.PagePosition(page=1)}
        )

        assert "## Next" not in self._texts(first)
        assert self._texts(second)[:2] == ["## Next", "b" * 35]

    def test_unbreakable_rejects_an_oversized_group(self) -> None:
        document = sl.presentations.paginate_text(
            sl.section(sl.unbreakable(sl.stack(sl.paragraph("a" * 30), sl.paragraph("b" * 30)))),
            key="atomic",
            chars=50,
        )

        with pytest.raises(sl.errors.UnsolvableLayoutError, match="no declared composition is feasible"):
            sl.planning.plan(document, target=DISCORD_V2_DPY27)

    def test_an_oversized_text_child_splits_losslessly(self) -> None:
        document = sl.presentations.paginate_text(sl.section(sl.paragraph("x" * 120)), key="prose", chars=50)

        first = sl.planning.plan(document, target=DISCORD_V2_DPY27)
        assert first.certificate is CertificateScope.FAMILY
        identity = next(iter(retained_allocation(first).regions))
        assert first.scene.pagers[0].pages is not None
        pages = [first.for_page({identity: index}) for index in range(first.scene.pagers[0].pages)]
        assert all(len(self._texts(page)[0]) <= 50 for page in pages)
        content = "".join(self._texts(result)[0] for result in pages)
        assert content == "x" * 120

    def test_widows_keep_three_children_on_the_last_page(self) -> None:
        document = sl.presentations.paginate_text(
            sl.section(*(sl.paragraph(str(index) * 20) for index in range(5))),
            key="widows",
            chars=65,
            widows=3,
        )

        last = sl.planning.plan(document, target=DISCORD_V2_DPY27, positions={"widows": sl.pages.PagePosition(page=1)})

        assert self._texts(last)[:3] == ["2" * 20, "3" * 20, "4" * 20]

    def test_a_large_region_preserves_all_children_with_bounded_search(self) -> None:
        document = sl.presentations.paginate_text(
            sl.section(*(sl.paragraph("x" * 10) for _ in range(100))),
            key="large-region",
            chars=100,
        )

        first = sl.planning.plan(document, target=DISCORD_V2_DPY27)

        assert first.certificate is CertificateScope.FAMILY
        identity = next(iter(retained_allocation(first).regions))
        assert first.scene.pagers[0].pages is not None
        pages = [first.for_page({identity: index}) for index in range(first.scene.pagers[0].pages)]
        assert all(sum(map(len, self._texts(page))) <= 100 for page in pages)
        assert [text for page in pages for text in self._texts(page)] == ["x" * 10] * 100
