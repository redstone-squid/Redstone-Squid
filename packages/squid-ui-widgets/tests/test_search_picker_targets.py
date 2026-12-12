"""Drive a search picker through the actions and options exposed by each target."""

from dataclasses import replace
from typing import Any

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
import squid_ui_widgets as sp
from squid_ui import testing
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack import scene as slack_scene
from squid_ui.planning.target import Target
from squid_ui.presentation_state import PresentationState


def _result_select(body: html_scene.HtmlBody | slack_scene.SlackMessage) -> tuple[str, list[str]]:
    if isinstance(body, slack_scene.SlackMessage):
        select = testing.find(body.blocks, slack_scene.SlackSelect)
        assert select.action is not None
        return select.action.action, [option.value for option in select.options]
    (select,) = (
        element
        for element in testing.find_all(body.children, html_scene.HtmlElement)
        if element.tag is html_scene.HtmlTag.SELECT
    )
    assert select.action is not None
    return select.action.action, [
        str(attribute.value)
        for option in select.children
        if isinstance(option, html_scene.HtmlElement)
        for attribute in option.attributes
        if attribute.name is html_scene.HtmlAttributeName.VALUE and attribute.value != ""  # Skip the menu prompt.
    ]


@pytest.mark.parametrize(
    ("target", "window"),
    [
        (squid_ui.ext.html.target(), 60),
        (
            squid_ui.ext.slack.message(
                limits=replace(
                    squid_ui.ext.slack.SLACK_MESSAGE_LIMITS,
                    components=replace(squid_ui.ext.slack.SLACK_COMPONENT_LIMITS, select_options=30),
                )
            ),
            30,
        ),
    ],
    ids=["html", "slack"],
)
async def test_search_picker_keeps_picks_across_large_source_pages(
    target: Target[Any, Any, Any, Any], window: int
) -> None:
    changes: list[tuple[int, ...]] = []

    async def picked(_event: sl.ActionEvent, entries: tuple[int, ...]) -> None:
        changes.append(entries)

    picker = sp.SearchPicker(
        lambda _query: sl.sources.list_source(range(120)),
        identity=str,
        label=str,
        maximum=2,
        pagination=sl.pages.auto(size=60),
        on_pick=picked,
    )

    presentation = PresentationState()

    def render() -> sl.planning.PlanResult[html_scene.HtmlBody | slack_scene.SlackMessage]:
        result = sl.planning.plan(testing.render_tree(picker), target=target, session=presentation)
        presentation.apply_updates(result.session_updates)
        return result

    await testing.submit(picker, "lookup.search", {"query": ""})
    session = picker.session
    assert session is not None and session.operation is not None
    await session.operation
    for start in (0, 60):
        page = render()
        if start:
            assert "lookup.remove.59" in page.bindings
        for offset in range(0, 60, window):
            if offset:
                await page.bindings["lookup.next"].handler(testing.press_event())
                page = render()
            if isinstance(page.scene.body, slack_scene.SlackMessage):
                assert ("lookup.previous" in page.bindings) == (start + offset > 0)
                assert ("lookup.next" in page.bindings) == (start + offset + window < 120)
            key, options = _result_select(page.scene.body)
            assert options == [str(i) for i in range(start + offset, start + offset + window)]
            if offset + window == 60:
                await page.bindings[key].handler(testing.selection_event(options[-1]))
        if start == 0:
            await render().bindings["lookup.next"].handler(testing.press_event())
            assert session.operation is not None
            await session.operation

    assert changes == [(59,), (59, 119)]
    assert {"lookup.remove.59", "lookup.remove.119"} <= render().bindings.keys()


def test_minimum_selection_is_readable_on_slack() -> None:
    async def picked(_event: sl.ActionEvent, _entries: tuple[str, ...]) -> None: ...

    picker = sp.SearchPicker(
        lambda _query: sl.sources.list_source(("one", "two")),
        identity=str,
        label=str,
        minimum=1,
        maximum=2,
        picked=("one",),
        on_pick=picked,
    )
    result = sl.planning.plan(testing.render_tree(picker), target=squid_ui.ext.slack.message())
    assert "one" in result.scene.body.text
    assert "lookup.search" in result.bindings
    assert "lookup.remove.one" not in result.bindings
