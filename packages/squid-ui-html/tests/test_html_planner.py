"""Semantic structure, form adaptation, explicit budgets, and caching for HTML planning."""

from datetime import UTC, date, datetime, time
from typing import Any, cast, override

import pytest

import squid_ui as sl
import squid_ui.ext.html
from squid_ui import scene, testing
from squid_ui.authoring import grids
from squid_ui.authoring.rosters import RosterEntry, RosterSlot, place_roster
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.errors import LayoutInvariantError, UnsolvableLayoutError
from squid_ui.ext.discord import primitives
from squid_ui.ext.discord.limits import Axis
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.html.target_types import HtmlTarget
from squid_ui.interactions import ActionEvent, SelectionEvent, SubmitEvent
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
from squid_ui.pages import PagePosition
from squid_ui.planning import ExactPlanCache, PartitionHintCache, ResourceCost
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.composition_search import CompositionInfeasibleError, CompositionUnsupportedError
from squid_ui.planning.result import PlanResult
from squid_ui.presentation_state import PresentationState
from squid_ui.target_types import Renderable


async def _ignore(_event: object) -> None: ...


async def _pressed(_event: ActionEvent) -> None:
    return None


async def _selected(_event: SelectionEvent) -> None:
    return None


async def _submitted(_event: SubmitEvent) -> None:
    return None


def _elements(result: PlanResult[html_scene.HtmlBody]) -> tuple[html_scene.HtmlElement, ...]:
    return testing.find_all(result.scene.body.children, html_scene.HtmlElement)


def test_html_target_has_an_unbounded_semantic_identity() -> None:
    target = squid_ui.ext.html.target()

    assert target.triple == "html.semantic+squid-ui.html"
    assert target.capacities == {}
    assert target.body_type is html_scene.HtmlBody
    assert sl.planning.plan(sl.paragraph("portable"), target=target).scene.target == "html.semantic"

    with pytest.raises(LayoutInvariantError, match="no reservable"):
        sl.planning.plan(sl.paragraph("x"), target=target, reservation=ResourceCost({Axis.COMPONENTS: 1}))


def test_primitives_are_rejected_by_html_planning() -> None:
    with pytest.raises(CompositionUnsupportedError):
        sl.planning.plan(primitives.Text("exact"), target=squid_ui.ext.html.target())  # type: ignore[arg-type]


def test_unknown_renderables_are_rejected_by_html_planning() -> None:
    class Unregistered(Renderable[HtmlTarget]):
        pass

    # A Renderable subclass nobody taught the vocabulary about is refused by name, not
    # misdescribed as a Discord primitive.
    with pytest.raises(CompositionUnsupportedError):
        sl.planning.plan(cast(Any, Unregistered()), target=squid_ui.ext.html.target())


def test_html_planner_preserves_semantic_structures_and_metadata() -> None:
    placement = place_roster(
        (RosterEntry("1", "Ada", "builders"),),
        (RosterSlot("builders", "Builders", 2),),
    )
    instant = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)
    document = sl.Document(
        (
            sl.stack(
                sl.section(
                    sl.paragraph("Summary"),
                    sl.bullets("One", "Two", key="bullets"),
                    sl.fields(sl.field("Author", "Ada"), sl.field("Version", "1")),
                    sl.table(
                        sl.columns(sl.column("Name"), sl.column("Value")),
                        sl.table_row("Door", "Fast"),
                        key="builds",
                    ),
                    sl.quote("Signal", attribution="Observer"),
                    sl.code("give @s stone", language="mcfunction"),
                    sl.figure(
                        sl.media_item("https://example.invalid/door.png", description="Door"),
                        caption="Preview",
                    ),
                    sl.media(
                        sl.media_item("https://example.invalid/one.png", description="One"),
                        sl.media_item("https://example.invalid/two.png", description="Two"),
                        key="gallery",
                    ),
                    sl.details("More", sl.paragraph("Details"), key="details"),
                    sl.status("Healthy", tone=sl.Tone.SUCCESS),
                    sl.progress(3, maximum=4, label="Complete"),
                    sl.metric(4, "Ticks", unit="gt"),
                    sl.timestamp(instant, label="Updated"),
                    sl.zoned_timestamp(ZonedDateTime(instant, "Europe/Berlin"), label="Local"),
                    title=sl.heading("Overview"),
                    thumbnail="https://example.invalid/thumb.png",
                ),
                sl.aside(sl.note("Caveat"), tone=sl.Tone.WARNING),
                sl.roster(placement, key="roster", on_join=_selected),
                sl.grid(
                    grids.GridCell("a", "A"),
                    grids.GridCell("b", "B", available=False),
                    columns=2,
                    key="grid",
                    on_pick=_selected,
                ),
                sl.items(
                    sl.item("First", sl.paragraph("First body"), key="first"),
                    sl.item("Second", sl.paragraph("Second body"), key="second"),
                    key="items",
                ),
                sl.navigation(
                    sl.nav_option("Overview", key="overview"),
                    sl.nav_option("History", key="history"),
                    key="nav",
                ),
            ),
            sl.actions(
                sl.action("Save", _pressed, key="save"),
                sl.link("Docs", "https://example.invalid/docs", key="docs"),
                sl.routed_action("Durable", "build:1:open", key="open"),
                key="actions",
                overflow="menu",
            ),
            sl.choices(
                *(sl.choice(f"Choice {index}", key=str(index)) for index in range(30)),
                key="choice",
                maximum=3,
                on_change=_ignore,
            ),
            sl.routed_choices(
                sl.choice("One", key="one"),
                sl.choice("Two", key="two"),
                key="route-choice",
                route_id="build:1:choice",
            ),
        ),
        key="semantic",
    )

    result = sl.planning.plan(document, target=squid_ui.ext.html.target(), localization=sl.text.Localization("en-GB"))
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

    result = sl.planning.plan(
        sl.form_trigger("Save", spec, key="edit", on_submit=_submitted),
        target=squid_ui.ext.html.target(),
        composition=sl.planning.CompositionOptions(automatic=True) if shared else None,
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
    published = next(
        element for element in controls if any(attribute.value == "published" for attribute in element.attributes)
    )
    assert any(attribute.name is html_scene.HtmlAttributeName.CHECKED for attribute in published.attributes)


def test_html_only_applies_authored_budgets_and_paging() -> None:
    unconstrained = sl.planning.plan(sl.paragraph("x" * 8000), target=squid_ui.ext.html.target())
    assert (
        sum(
            len(node.content)
            for node in testing.walk(unconstrained.scene.body.children)
            if isinstance(node, html_scene.HtmlText)
        )
        == 8000
    )
    assert unconstrained.scene.pagers == ()

    constrained = sl.planning.plan(
        sl.presentations.character_budget(sl.truncate(sl.paragraph("abcdefghij")), min=2, prefer=4),
        target=squid_ui.ext.html.target(),
    )
    assert any(event.code == "composition.effect" for event in constrained.report.events)
    assert "abc" in [
        node.content for node in testing.walk(constrained.scene.body.children) if isinstance(node, html_scene.HtmlText)
    ]
    with pytest.raises(CompositionInfeasibleError):
        sl.planning.plan(
            sl.presentations.character_budget(sl.truncate(sl.paragraph("abcdefghij")), min=2, prefer=4),
            target=squid_ui.ext.html.target(),
            strict=True,
        )

    paged = sl.semantic.Paged(
        sl.stack(sl.paragraph("aaaa"), sl.paragraph("bbbb"), sl.paragraph("cccc")),
        key="manual",
        chars=5,
    )
    second = sl.planning.plan(paged, target=squid_ui.ext.html.target(), positions={"manual": PagePosition(page=1)})
    assert second.scene.pagers[0].page == 1
    assert "bbbb" in [
        node.content for node in testing.walk(second.scene.body.children) if isinstance(node, html_scene.HtmlText)
    ]
    assert "aaaa" not in [
        node.content for node in testing.walk(second.scene.body.children) if isinstance(node, html_scene.HtmlText)
    ]


def test_html_searches_authored_fallbacks_only_under_an_explicit_budget() -> None:
    fallback = sl.fallback(sl.paragraph("preferred is too long"), sl.paragraph("short"))

    preferred = sl.planning.plan(fallback, target=squid_ui.ext.html.target())
    constrained = sl.planning.plan(
        sl.presentations.character_budget(fallback, min=3, prefer=5), target=squid_ui.ext.html.target()
    )

    assert "preferred is too long" in [
        node.content for node in testing.walk(preferred.scene.body.children) if isinstance(node, html_scene.HtmlText)
    ]
    assert "short" in [
        node.content for node in testing.walk(constrained.scene.body.children) if isinstance(node, html_scene.HtmlText)
    ]
    assert constrained.report.search is not None
    assert any(
        event.code == "composition.effect" and event.message == "Replacement" for event in constrained.report.events
    )
    with pytest.raises(CompositionInfeasibleError):
        sl.planning.plan(
            sl.presentations.character_budget(fallback, min=3, prefer=5), target=squid_ui.ext.html.target(), strict=True
        )


def test_html_plans_assets_and_rebuilds_ephemeral_bindings_on_cache_hits() -> None:
    asset = sl.document.Asset("report", "report.txt", "text/plain", sl.document.InlineAsset(b"report"))
    cache = PartitionHintCache()
    snapshot = ExactPlanCache()
    first = sl.planning.plan(
        sl.download(asset, label="Report", key="report"),
        target=squid_ui.ext.html.target(),
        cache=cache,
        snapshot=snapshot,
    )
    exact = sl.planning.plan(
        sl.download(asset, label="Report", key="report"),
        target=squid_ui.ext.html.target(),
        cache=cache,
    )

    assert first.scene.assets == (scene.Asset(key="report", name="report.txt", media_type="text/plain"),)
    assert first.resources["asset:report"] == asset
    assert exact.metrics.partition_hint


def test_stale_remembered_selections_are_dropped_by_html_planning() -> None:
    # These uncontrolled selections are remembered in presentation state. Removed destinations
    # must not remain selected in the scene; navigation falls back to an available destination.
    session = PresentationState()
    session.node_values["entries"] = "gone"
    session.node_values["nav"] = "gone"
    document = sl.stack(
        sl.items(sl.item("One", sl.paragraph("first"), key="one"), key="entries"),
        sl.navigation(sl.nav_option("Home", key="home"), sl.nav_option("Away", key="away"), key="nav"),
    )

    result = sl.planning.plan(document, target=squid_ui.ext.html.target(), session=session)

    current = [
        attribute.value
        for element in _elements(result)
        if element.tag is html_scene.HtmlTag.BUTTON
        for attribute in element.attributes
        if attribute.name is html_scene.HtmlAttributeName.ARIA_CURRENT
    ]
    assert current == ["page"], "navigation falls back to the first available destination"


def test_html_paging_honors_min_fill() -> None:
    # Shared search prefers fewer pages, then the requested minimum fill.
    # Exact cuts without that preference need not balance the page lengths.
    def build(min_fill: int) -> sl.semantic.Paged:
        return sl.semantic.Paged(
            sl.stack(sl.paragraph("aaaa"), sl.paragraph("bbbb"), sl.paragraph("cccc"), sl.paragraph("dddd")),
            key="filled",
            chars=12,
            min_fill=min_fill,
        )

    def first_page_text(result) -> str:
        return "".join(
            child.content
            for node in testing.walk(result.scene.body.children)
            if isinstance(node, html_scene.HtmlElement) and node.tag is html_scene.HtmlTag.P
            for child in node.children
            if isinstance(child, html_scene.HtmlText) and child.content in {"aaaa", "bbbb", "cccc", "dddd"}
        )

    default = sl.planning.plan(build(0), target=squid_ui.ext.html.target())
    assert default.certificate is CertificateScope.FAMILY
    assert default.scene.pagers[0].pages == 2

    filled = sl.planning.plan(build(9), target=squid_ui.ext.html.target())
    assert first_page_text(filled) == "aaaabbbbcccc"


def test_html_character_pages_reconstruct_styled_prose_without_counting_chrome() -> None:
    result = sl.planning.plan(
        sl.presentations.paginate_text(sl.paragraph(sl.strong("x" * 90)), key="body", chars=30),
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


def test_html_character_pages_keep_unbreakable_groups_intact() -> None:
    document = sl.presentations.paginate_text(
        sl.unbreakable(sl.stack(sl.paragraph("a" * 4), sl.paragraph("b" * 4))), key="body", chars=5
    )
    with pytest.raises(UnsolvableLayoutError):
        sl.planning.plan(document, target=squid_ui.ext.html.target())


async def test_html_list_page_ownership_drives_navigation_without_cursor_writes() -> None:
    seen: list[int] = []

    async def changed(event: sl.PageEvent) -> None:
        seen.append(event.page)

    result = sl.planning.plan(
        sl.bullets("a", "b", "c", key="list", ordered=True, page_size=2, page=1, on_change=changed),
        target=squid_ui.ext.html.target(),
    )
    entries = [item for item in _elements(result) if item.tag is html_scene.HtmlTag.LI]
    assert len(entries) == 1
    assert testing.texts(entries[0].children) == ["c"]
    assert html_scene.HtmlAttribute(html_scene.HtmlAttributeName.VALUE, 3) in entries[0].attributes
    session = PresentationState()
    session.apply_updates(result.session_updates)
    assert not session.cursors
    await result.bindings["__cursor_previous.list"].handler(testing.press_event())
    assert seen == [0]


def test_html_routed_paging_rebuilds_route_ids_with_a_shared_cache() -> None:
    cache = PartitionHintCache()
    for prefix in ("old", "new"):
        result = sl.planning.plan(
            sl.presentations.paginate_text(
                sl.stack(sl.paragraph("aaaa"), sl.paragraph("bbbb")),
                key="region",
                chars=4,
                page=sl.RoutedPage(
                    -1, lambda page, prefix=prefix: f"{prefix}:{page}", lambda prefix=prefix: f"{prefix}:seek"
                ),
            ),
            target=squid_ui.ext.html.target(),
            cache=cache,
        )
        assert result.scene.pagers[0].page == 1
        assert not result.bindings
        assert all(item.route.route_id.startswith(prefix) for item in _elements(result) if item.route is not None)


@pytest.mark.parametrize("base", list(sl.Tone))
def test_custom_roles_preserve_builtin_target_behavior(base: sl.Tone) -> None:
    def document(tone: sl.Tone | sl.Role) -> sl.LayoutNode:
        return sl.stack(
            sl.aside("Aside", tone=tone),
            sl.status("Status", tone=tone),
            sl.actions(sl.action("Go", _pressed, key="go", tone=tone), key="actions", overflow="menu"),
        )

    builtin = sl.planning.plan(document(base), target=squid_ui.ext.html.target())
    custom = sl.planning.plan(document(sl.Role("app.custom", base)), target=squid_ui.ext.html.target())
    assert custom.scene == builtin.scene


def test_html_initial_anchor_is_consumed_by_the_delivered_cursor() -> None:
    presentation = PresentationState()
    document = sl.bullets(
        *(sl.bullet(str(index), key=str(index)) for index in range(6)),
        key="entries",
        page_size=2,
        page=sl.pages.InitialPage(anchor="4"),
    )
    planned = sl.planning.plan(document, target=squid_ui.ext.html.target(), session=presentation)
    assert planned.scene.pagers[0].page == 2
    presentation.apply_updates(planned.session_updates)
    presentation.move_cursor("entries", PagePosition(page=0))
    manual = sl.planning.plan(document, target=squid_ui.ext.html.target(), session=presentation)
    assert manual.scene.pagers[0].page == 0
