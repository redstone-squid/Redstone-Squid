"""Slack message, Home, and modal planning behavior."""

from datetime import UTC, datetime

import pytest

import squid_ui as sl
import squid_ui.ext.slack
from squid_ui.ext.slack import scene as slack_scene
from squid_ui.ext.slack.limits import SlackAxis
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.interactions import ActionEvent, SubmitEvent, forms
from squid_ui.planning import ResourceCost
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.result import PlanSeverity
from squid_ui.planning.target import AdapterProfile
from tests.support.planning import retained_allocation


async def _ignore(_event: object) -> None: ...


ADAPTER = AdapterProfile(SlackAdapter, "tests.slack", ">=3.43,<4")
MESSAGE = squid_ui.ext.slack.message_target(adapter=ADAPTER)


async def _pressed(_event: ActionEvent) -> None: ...


async def _submitted(_event: SubmitEvent) -> None: ...


def test_message_compiles_text_actions_dates_and_accessible_fallback() -> None:
    instant = datetime(2026, 8, 29, 12, 30, tzinfo=UTC)
    result = sl.planning.plan(
        sl.stack(
            sl.heading("Build **review**"),
            sl.paragraph("See [docs](https://example.invalid/docs) & stay safe"),
            sl.timestamp(instant),
            sl.choices(
                sl.choice("Approved", key="yes", description="Notify <reviewers> & publish"),
                sl.choice("Rejected", key="no"),
                key="status",
                placeholder="Set status",
                on_change=_ignore,
            ),
            sl.actions(
                sl.action("Approve", _pressed, key="approve", tone=sl.Tone.SUCCESS),
                sl.link("Source", "https://example.invalid/source", key="source"),
                key="actions",
                overflow="menu",
            ),
        ),
        target=MESSAGE,
    )

    assert isinstance(result.scene.body, slack_scene.SlackMessage)
    assert "Build **review**" in result.scene.body.text
    assert any(isinstance(block, slack_scene.SlackHeader) for block in result.scene.body.blocks)
    assert any(
        isinstance(block, slack_scene.SlackSection) and block.text is not None and "<!date^" in block.text.content
        for block in result.scene.body.blocks
    )
    assert "Set status\nApproved\nNotify &lt;reviewers&gt; &amp; publish\nRejected" in result.scene.body.text
    actions = result.scene.body.blocks[-1]
    assert isinstance(actions, slack_scene.SlackActions)
    assert [button.style for button in actions.elements if isinstance(button, slack_scene.SlackButton)] == [
        slack_scene.SlackButtonStyle.PRIMARY,
        slack_scene.SlackButtonStyle.DEFAULT,
    ]
    assert set(result.bindings) == {"approve", "status"}


def test_slack_picker_pages_at_the_native_option_limit() -> None:
    limit = MESSAGE.limits.components.select_options
    keys = [str(i) for i in range(limit + 1)]
    picker = sl.choices(*(sl.choice(key, key=key) for key in keys), key="pick", on_change=_ignore)
    result = sl.planning.plan(picker, target=MESSAGE)

    assert result.scene.pagers[0].pages == 2
    region = sl.planning.OccurrenceId(("root", "pick"))
    seen = []
    for index in range(2):
        page = retained_allocation(result).select({region: index})
        select = next(
            element
            for block in page.scene.body.blocks
            if isinstance(block, slack_scene.SlackActions)
            for element in block.elements
            if isinstance(element, slack_scene.SlackSelect) and element.action and element.action.action == "pick"
        )
        assert len(select.options) <= limit
        seen.extend(option.value for option in select.options)
    assert seen == keys


@pytest.mark.parametrize("shared", [False, True])
def test_message_form_is_a_modal_trigger_button_with_form_binding(shared: bool) -> None:
    spec = forms.FormSpec("Edit build", (forms.TextField("Name", "name"),))
    result = sl.planning.plan(
        sl.form_trigger("Edit", spec, key="edit", on_submit=_submitted),
        target=MESSAGE,
        composition=sl.planning.CompositionOptions(automatic=True) if shared else None,
    )

    assert len(result.scene.body.blocks) == 1
    assert isinstance(result.scene.body.blocks[0], slack_scene.SlackActions)
    assert set(result.bindings) == {"edit"}
    assert set(result.form_bindings) == {"edit"}


def test_block_reservation_and_strict_degradation() -> None:
    document = sl.stack(*(sl.paragraph(f"Block {index}").optional() for index in range(3)))
    result = sl.planning.plan(document, target=MESSAGE, reservation=ResourceCost({SlackAxis.BLOCKS: 49}))

    assert len(result.scene.body.blocks) == 1
    assert any(event.severity is PlanSeverity.DEGRADATION for event in result.report.events)
    with pytest.raises(CompositionInfeasibleError):
        sl.planning.plan(
            document,
            target=MESSAGE,
            reservation=ResourceCost({SlackAxis.BLOCKS: 49}),
            strict=True,
        )


def test_slack_keeps_literal_markdown_punctuation_literal() -> None:
    name = "*Ada*"
    value = sl.md_tr(t"Hello **{name}**", key="hello")
    result = sl.planning.plan(sl.fallback(sl.paragraph(value), sl.paragraph("Hello *Ada*")), target=MESSAGE)
    section = result.scene.body.blocks[0]
    assert isinstance(section, slack_scene.SlackSection)
    assert section.text is not None
    assert section.text.kind is slack_scene.SlackTextKind.PLAIN
    assert section.text.content == "Hello *Ada*"
    assert any(event.code == "composition.effect" for event in result.report.events)
