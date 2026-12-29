"""Composition targets evaluate full semantic candidates without legacy planners."""

from dataclasses import replace
from pathlib import Path

import pytest

import squid_ui as ui
from squid_ui.authoring.presentations import ref
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.html.composition import HtmlCompositionRules
from squid_ui.ext.slack import SlackComponentLimits, SlackMessageLimits
from squid_ui.ext.slack.composition import SlackCompositionRules
from squid_ui.ext.slack.scene import SlackMessage
from squid_ui.ext.slack.surfaces import MessageSurface
from squid_ui.paths import Wrapped
from squid_ui.planning.composition import (
    BuiltComposition,
    CandidateComposition,
    CapacityExceeded,
    Evaluation,
    LocalCapacityExceeded,
    OccurrenceId,
    PlanningContext,
    SemanticOccurrence,
    WorkBudget,
    build_composition,
    select_composition,
)
from squid_ui.planning.realizations import TableRealization
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.target_types import Axis, RenderTarget


def test_v2_shares_an_unread_attachment_across_sibling_regions(tmp_path: Path) -> None:
    asset = ui.file(tmp_path / "not-fetched.schem")
    node = ui.stack(
        ui.paginated(ui.download(asset, key="file"), key="left", title="Left"),
        ui.paginated(ui.download(asset, key="file"), key="right", title="Right"),
        key="root",
    )
    rules = V2CompositionRules[RenderTarget](V2Limits(attachments=1))
    context = PlanningContext(WorkBudget(100))
    occurrence = SemanticOccurrence(OccurrenceId(("root",)), semantic_graph(node), ref("root"))
    candidate = select_composition(occurrence, rules, context, selections={})
    assert isinstance(candidate, CandidateComposition)
    result = build_composition(candidate, rules, context)
    assert isinstance(result, BuiltComposition)
    assert result.evaluation.cost.get(Axis.ATTACHMENTS) == 1
    assert result.evaluation.cost.get(Axis.COMPONENTS) == 4
    assert len(result.body.children) == 4


def test_slack_native_overflow_is_a_candidate_failure_and_records_keep_every_cell() -> None:
    node = ui.table(
        ui.columns(*(ui.column(f"C{i}", key=f"c{i}") for i in range(3))),
        *(ui.table_row(*(f"r{row}c{column}" for column in range(3)), key=f"r{row}") for row in range(3)),
        key="table",
    )
    limits = SlackMessageLimits(components=SlackComponentLimits(table_rows=3, table_columns=2))
    rules, context = (
        SlackCompositionRules[RenderTarget, SlackMessage](MessageSurface(limits)),
        PlanningContext(WorkBudget(200)),
    )
    occurrence = SemanticOccurrence(OccurrenceId(("root",)), semantic_graph(node), ref("table"))
    native = select_composition(occurrence, rules, context, selections={occurrence.identity: "table"})
    assert isinstance(native, CandidateComposition)
    rejected = build_composition(native, rules, context)
    assert isinstance(rejected, Evaluation)
    assert {failure.limit for failure in rejected.violations if isinstance(failure, LocalCapacityExceeded)} == {
        "table.columns",
        "table.rows",
    }
    records = select_composition(occurrence, rules, context, selections={occurrence.identity: "records"})
    assert isinstance(records, CandidateComposition)
    assert isinstance(records.offer.payload, TableRealization)
    assert records.offer.payload.rows[2].cells[2].reference == ref("table", "rows", "r2", "c2")
    result = build_composition(records, rules, context)
    assert isinstance(result, BuiltComposition)
    assert len(result.body.blocks) == 3
    assert all(f"r{row}c{column}" in result.body.text for row in range(3) for column in range(3))
    assert all(f"C{column}: r{row}c{column}" in result.body.text for row in range(3) for column in range(3))
    assert result.evaluation.effects == ()


def test_independent_validation_detects_changed_text_even_at_equal_cost() -> None:
    node = ui.paragraph("original", key="text")
    rules, context = V2CompositionRules[RenderTarget](), PlanningContext(WorkBudget(100))
    occurrence = SemanticOccurrence(OccurrenceId(("root",)), semantic_graph(node), ref("text"))
    candidate = select_composition(occurrence, rules, context, selections={})
    assert isinstance(candidate, CandidateComposition)
    evaluation = rules.evaluate(candidate, context)
    assert evaluation.preparation is not None
    body = rules.build(evaluation.preparation, context)
    text = body.children[0]
    assert isinstance(text, discord_scene.Text)
    corrupt = replace(body, children=(replace(text, content="replaced"),))
    with pytest.raises(DrawInvariantError, match="disagrees with evaluation"):
        rules.validate(corrupt, evaluation, context)


def test_html_preserves_table_structure_and_source_references() -> None:
    node = ui.table(
        ui.columns(ui.column("A", key="a"), ui.column("B", key="b")), ui.table_row("1", "2", key="r"), key="table"
    )
    rules, context = HtmlCompositionRules[RenderTarget](), PlanningContext(WorkBudget(100))
    occurrence = SemanticOccurrence(OccurrenceId(("root",)), semantic_graph(node), ref("table"))
    candidate = select_composition(occurrence, rules, context, selections={occurrence.identity: "table"})
    assert isinstance(candidate, CandidateComposition)
    assert isinstance(candidate.offer.payload, TableRealization)
    assert candidate.offer.payload.rows[0].cells[1].reference == ref("table", "rows", "r", "b")
    result = build_composition(candidate, rules, context)
    assert isinstance(result, BuiltComposition)
    assert result.evaluation.text == ("A", "B", "1", "2")
    table = result.body.children[0]
    assert isinstance(table, html_scene.HtmlElement) and table.tag == html_scene.HtmlTag.TABLE
    assert tuple(child.tag for child in table.children if isinstance(child, html_scene.HtmlElement)) == (
        html_scene.HtmlTag.THEAD,
        html_scene.HtmlTag.TBODY,
    )


def test_unbounded_html_enforces_authored_text_budgets() -> None:
    node = ui.paragraph("Too much for an authored budget", key="text").budget(min=0, prefer=3)
    rules, context = HtmlCompositionRules[RenderTarget](), PlanningContext(WorkBudget(100))
    occurrence = SemanticOccurrence(OccurrenceId(("root",)), semantic_graph(node), ref(Wrapped("text")))
    candidate = select_composition(occurrence, rules, context, selections={})
    assert isinstance(candidate, CandidateComposition)
    rejected = build_composition(candidate, rules, context)
    assert isinstance(rejected, Evaluation)
    assert rejected.violations == (CapacityExceeded(occurrence.identity, Axis.DISPLAY_TEXT, 31, 3),)
