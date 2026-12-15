"""Semantic structure, form adaptation, explicit budgets, and caching for HTML planning."""

from datetime import UTC, date, datetime, time
from typing import override

import pytest

import squid_ui as ui
import squid_ui.ext.html
from squid_ui import scene, testing
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.ext.html import scene as html_scene
from squid_ui.interactions import ActionEvent, SubmitEvent
from squid_ui.interactions.forms import (
    BoolField,
    ChoiceField,
    ChoiceOption,
    DateField,
    DateTimeField,
    DurationField,
    ExtensionField,
    FloatField,
    FormSpec,
    FormText,
    IntField,
    MultiChoiceField,
    ScaleField,
    TextAreaField,
    TextField,
    TimeField,
    ZonedDateTimeField,
)
from squid_ui.planning import ExactPlanCache, PartitionHintCache
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.result import PlanResult


async def _ignore(_event: object) -> None: ...


async def _pressed(_event: ActionEvent) -> None:
    return None


async def _submitted(_event: SubmitEvent) -> None:
    return None


def _elements(result: PlanResult[html_scene.HtmlBody]) -> tuple[html_scene.HtmlElement, ...]:
    return testing.find_all(result.scene.body.children, html_scene.HtmlElement)


def test_html_planner_preserves_semantic_structures_and_metadata() -> None:
    instant = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)
    document = ui.Document(
        (
            ui.stack(
                ui.section(
                    ui.paragraph("Summary"),
                    ui.bullets("One", "Two", key="bullets"),
                    ui.fields(ui.field("Author", "Ada"), ui.field("Version", "1")),
                    ui.table(
                        ui.columns(ui.column("Name"), ui.column("Value")),
                        ui.table_row("Door", "Fast"),
                        key="builds",
                    ),
                    ui.quote("Signal", attribution="Observer"),
                    ui.code("give @s stone", language="mcfunction"),
                    ui.figure(
                        ui.media_item("https://example.invalid/door.png", description="Door"),
                        caption="Preview",
                    ),
                    ui.media(
                        ui.media_item("https://example.invalid/one.png", description="One"),
                        ui.media_item("https://example.invalid/two.png", description="Two"),
                        key="gallery",
                    ),
                    ui.details("More", ui.paragraph("Details"), key="details"),
                    ui.status("Healthy", tone=ui.Tone.SUCCESS),
                    ui.progress(3, maximum=4, label="Complete"),
                    ui.metric(4, "Ticks", unit="gt"),
                    ui.timestamp(instant, label="Updated"),
                    ui.zoned_timestamp(ZonedDateTime(instant, "Europe/Berlin"), label="Local"),
                    title=ui.heading("Overview"),
                    thumbnail="https://example.invalid/thumb.png",
                ),
                ui.aside(ui.note("Caveat"), tone=ui.Tone.WARNING),
                ui.choices(
                    ui.choice_row(ui.choice("A", key="a"), ui.choice("B", key="b", available=False)),
                    key="grid",
                    on_change=_ignore,
                ),
                ui.items(
                    ui.item("First", ui.paragraph("First body"), key="first"),
                    ui.item("Second", ui.paragraph("Second body"), key="second"),
                    key="items",
                ),
                ui.navigation(
                    ui.nav_option("Overview", key="overview"),
                    ui.nav_option("History", key="history"),
                    key="nav",
                ),
            ),
            ui.actions(
                ui.action("Save", _pressed, key="save"),
                ui.link("Docs", "https://example.invalid/docs", key="docs"),
                ui.routed_action("Durable", "build:1:open", key="open"),
                key="actions",
                overflow="menu",
            ),
            ui.choices(
                *(ui.choice(f"Choice {index}", key=str(index)) for index in range(30)),
                key="choice",
                maximum=3,
                on_change=_ignore,
            ),
            ui.routed_choices(
                ui.choice("One", key="one"),
                ui.choice("Two", key="two"),
                key="route-choice",
                route_id="build:1:choice",
            ),
        ),
        key="semantic",
    )

    result = ui.planning.plan(document, target=squid_ui.ext.html.target(), localization=ui.text.Localization("en-GB"))
    elements = _elements(result)
    tags = {element.tag for element in elements}

    assert {
        html_scene.HtmlTag.SECTION,
        html_scene.HtmlTag.ASIDE,
        html_scene.HtmlTag.TABLE,
        html_scene.HtmlTag.BLOCKQUOTE,
        html_scene.HtmlTag.CODE,
        html_scene.HtmlTag.FIGURE,
        html_scene.HtmlTag.FIGCAPTION,
        html_scene.HtmlTag.DETAILS,
        html_scene.HtmlTag.PROGRESS,
        html_scene.HtmlTag.TIME,
        html_scene.HtmlTag.NAV,
    } <= tags
    choice = next(
        element
        for element in elements
        if element.tag is html_scene.HtmlTag.SELECT
        and any(attribute.value == "choice" for attribute in element.attributes)
    )
    assert len(choice.children) == 30
    assert html_scene.HtmlAttribute(html_scene.HtmlAttributeName.MULTIPLE, value=True) in choice.attributes
    assert choice.form == html_scene.HtmlFormRef("choice", "choice")
    assert result.scene.body.locale == "en-GB"
    assert {"save", "choice", "details.toggle", "grid.a"} <= set(result.bindings)
    assert any(element.route == html_scene.HtmlRouteRef("build:1:open") for element in elements)
    assert any(element.route == html_scene.HtmlRouteRef("build:1:choice") for element in elements)


class _PortableExtension(ExtensionField[str]):
    capability = "forms.test.native"

    @override
    def parse(self, raw: object) -> str | None:
        # Planning substitutes the fallback field; this test does not submit or parse input.
        return None if raw is None else str(raw)


@pytest.mark.parametrize("shared", [False, True])
def test_html_planner_renders_portable_forms_inline_with_prefill(shared: bool) -> None:
    spec = FormSpec(
        "Edit build",
        (
            FormText("All fields are native"),
            TextField("Name", "name", placeholder="Door", minimum=2, maximum=80),
            TextAreaField("Notes", "notes"),
            IntField("Ticks", "ticks", minimum=1, maximum=20),
            FloatField("Rate", "rate", minimum=0.0, maximum=1.0),
            DurationField("Delay", "delay"),
            DateField("Day", "day", minimum=date(2026, 1, 1)),
            TimeField("Time", "time", minimum=time(8, 0)),
            DateTimeField("Instant", "instant"),
            ZonedDateTimeField("Local", "local", timezone="Europe/Berlin"),
            ScaleField("Rating", "rating", minimum=1, maximum=5),
            ChoiceField("Mode", "mode", options=(ChoiceOption("fast", "Fast", "fast"),)),
            MultiChoiceField(
                "Tags",
                "tags",
                options=(ChoiceOption("door", "Door", "door"), ChoiceOption("logic", "Logic", "logic")),
                maximum=2,
            ),
            BoolField("Published", "published", required=False),
            _PortableExtension(
                "Portable",
                "portable",
                fallback=TextField(label="Portable fallback", key="portable"),
            ),
        ),
        prefill={"name": '"><script>alert(1)</script>', "tags": ("door",), "published": True},
    )

    result = ui.planning.plan(
        ui.form_trigger("Save", spec, key="edit", on_submit=_submitted),
        target=squid_ui.ext.html.target(),
        composition=ui.planning.CompositionOptions(automatic=True) if shared else None,
    )
    elements = _elements(result)
    controls = [
        element
        for element in elements
        if element.tag in {html_scene.HtmlTag.INPUT, html_scene.HtmlTag.TEXTAREA, html_scene.HtmlTag.SELECT}
    ]
    names = {
        attribute.value
        for element in controls
        for attribute in element.attributes
        if attribute.name is html_scene.HtmlAttributeName.NAME
    }

    assert set(spec.field_keys) == names
    portable = result.form_bindings["edit"].spec.items[-1]
    assert isinstance(portable, TextField)
    assert portable.label == "Portable fallback"
    assert result.bindings["edit"].mode.value == "exclusive"
    assert all(element.form is not None for element in controls)
    name = next(element for element in controls if element.form and element.form.field_name == "name")
    assert html_scene.HtmlAttribute(html_scene.HtmlAttributeName.MINLENGTH, 2) in name.attributes
    assert html_scene.HtmlAttribute(html_scene.HtmlAttributeName.MAXLENGTH, 80) in name.attributes
    published = next(
        element for element in controls if any(attribute.value == "published" for attribute in element.attributes)
    )
    assert any(attribute.name is html_scene.HtmlAttributeName.CHECKED for attribute in published.attributes)


def test_html_plans_assets_and_rebuilds_ephemeral_bindings_on_cache_hits() -> None:
    asset = ui.assets.Asset("report", "report.txt", "text/plain", ui.assets.InlineAsset(b"report"))
    cache = PartitionHintCache()
    snapshot = ExactPlanCache()
    first = ui.planning.plan(
        ui.download(asset, label="Report", key="report"),
        target=squid_ui.ext.html.target(),
        cache=cache,
        snapshot=snapshot,
    )
    exact = ui.planning.plan(
        ui.download(asset, label="Report", key="report"),
        target=squid_ui.ext.html.target(),
        cache=cache,
    )

    assert first.scene.assets == (scene.Asset(key="report", name="report.txt", media_type="text/plain"),)
    assert first.asset("report") == asset
    assert not exact.metrics.partition_hint


def test_html_character_pages_reconstruct_styled_prose_without_counting_chrome() -> None:
    result = ui.planning.plan(
        ui.paragraph(ui.strong("x" * 90)).paged(key="body", chars=30),
        target=squid_ui.ext.html.target(),
        strict=True,
    )
    assert result.certificate is CertificateScope.FAMILY
    (region,) = result.report.regions
    fragments: list[str] = []
    for index in range(region.pages):
        page = result.for_page({region.identity: index})
        strong = [
            node
            for node in testing.walk(page.scene.body.children)
            if isinstance(node, html_scene.HtmlElement) and node.tag is html_scene.HtmlTag.STRONG
        ]
        text = "".join(
            part.content for node in strong for part in node.children if isinstance(part, html_scene.HtmlText)
        )
        assert 0 < len(text) <= 30
        assert not page.report.events
        fragments.append(text)
    assert "".join(fragments) == "x" * 90


def test_html_routed_paging_rebuilds_route_ids_with_a_shared_cache() -> None:
    cache = PartitionHintCache()
    for prefix in ("old", "new"):
        result = ui.planning.plan(
            ui.stack(ui.paragraph("aaaa"), ui.paragraph("bbbb")).paged(
                key="region",
                chars=4,
                page=ui.RoutedPage(
                    -1, lambda page, prefix=prefix: f"{prefix}:{page}", lambda prefix=prefix: f"{prefix}:seek"
                ),
            ),
            target=squid_ui.ext.html.target(),
            cache=cache,
        )
        assert result.scene.pagers[0].page == 1
        assert not result.bindings
        assert all(item.route.route_id.startswith(prefix) for item in _elements(result) if item.route is not None)
