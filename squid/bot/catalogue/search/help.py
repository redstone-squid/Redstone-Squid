"""Search reference and runnable examples for the catalogue's two scopes."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.routes import AppRequest
from squid.bot.ui import tr
from squid.core.builds.domain import BuildCategory
from squid.core.catalogue.domain.baseline import baseline_search_option
from squid.core.records.domain import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.search.application.completion import render_value
from squid_i18n import md_tr
from squid_ui.authoring.semantic import Fields, Paragraph, Stack
from squid_ui.content.text import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.selectors import select

# Examples are also parsed in tests so the reference cannot drift from the query language.
BUILD_EXAMPLES = (
    (tr(t"search-example-compact = Compact doors"), "door width<=5 height<=6"),
    (tr(t"search-example-tags = Narrow builds with either tag"), "width<=5 tag:any(slim,seamless)"),
    (tr(t"search-example-exclude = Exclude a restriction"), "door NOT restriction:observerless"),
    (tr(t"search-example-dates = Completion date range"), "completion_at:[2025-01-01 TO 2025-12-31]"),
)
RECORD_EXAMPLES = (
    (
        tr(t"search-example-fastest-tall-doors = All-time fastest doors at least 3 blocks tall"),
        "kind:door criterion:fastest version_scope:all_time door_height>=3",
    ),
    (
        tr(t"search-example-long-extenders = Current smallest extenders reaching at least 4 blocks"),
        "kind:extender criterion:smallest version_scope:up_to_date extender_length>=4",
    ),
    (
        tr(t"search-example-combined = Combined record titles"),
        "criterion:fastest_smallest OR criterion:smallest_fastest",
    ),
)


def baseline_search_hint() -> Text | None:
    baseline = baseline_search_option()
    if baseline is None:
        return None
    name, opposite = baseline.name, baseline.opposite
    query = "restriction:" + render_value(name, quoted=True)
    return md_tr(
        t"search-baseline-help = Search ignores your title preference. Leave “incl. {opposite}” out of the name you type. "
        t"Add `{query}` for {name}, or `NOT {query}` for the others."
    )


def search_help(
    *,
    records: bool,
    apply_example: Callable[[str, ui.PressEvent[AppRequest]], Awaitable[None]],
) -> widgets.Tabs[ComponentsV2Target, AppRequest]:
    """Build the tabbed search reference shown above the catalogue's active view."""
    if records:
        criteria = ", ".join(title.value for title in RecordCriterion)
        kinds = ", ".join(kind.value for kind in BuildKind)
        scopes = ", ".join(scope.value for scope in RecordVersionShortcut)
        fields = (
            _entry(
                tr(t"search-reference-label-record-type = Record criterion"),
                md_tr(t"search-reference-record-type = `criterion:` {criteria}"),
            ),
            _entry(
                tr(t"search-reference-label-kind = Kind"),
                md_tr(t"search-reference-kind = `kind:` {kinds}"),
            ),
            _entry(
                tr(t"search-reference-label-category-size = Category dimensions"),
                md_tr(
                    t"search-reference-category-size = `door_width`, `door_height>=3`, and `door_depth` measure the "
                    t"opening in blocks. Use `extender_length>=4` for an extender's reach."
                ),
            ),
            _entry(
                tr(t"search-reference-label-category-features = Category features"),
                md_tr(
                    t'search-reference-category-features = `orientation:trapdoor`, `type:"full seamless"`, '
                    t"`restriction:observerless`. Quote names with spaces."
                ),
            ),
            _entry(
                tr(t"search-reference-label-holder-measurements = Record-holding build measurements"),
                md_tr(
                    t"search-reference-holder-measurements = `volume<=100 opening_time<=10gt` matches when one "
                    t"holder meets both limits. Times can use `gt` (game ticks), `rt` (redstone ticks) or `s` (seconds)."
                ),
            ),
            _entry(
                tr(t"search-reference-label-version-scope = Version scope"),
                md_tr(t"search-reference-version-scope = `version_scope:` {scopes}"),
            ),
            _entry(
                tr(t"search-reference-label-title = Title words"),
                md_tr(t"search-reference-record-title = `title:door`"),
            ),
            ui.paragraph(
                tr(
                    t"search-reference-record-types = The Smallest, Fastest and First buttons match records of any "
                    t"selected type, together with your query."
                )
            ),
        )
    else:
        categories = ", ".join(kind.value for kind in BuildCategory)
        fields = (
            ui.paragraph(
                md_tr(
                    t"search-reference-intro = Type words to match titles and descriptions. Add filter lists every "
                    t"field and its known values, or type filters yourself, like `width<=5`."
                )
            ),
            _entry(
                tr(t"search-reference-label-kind = Kind"),
                md_tr(t"search-reference-build-kind = `kind:door` · {categories}"),
            ),
            _entry(
                tr(t"search-reference-label-size = Size"),
                md_tr(
                    t"search-reference-size = `width<=5`, `height:[3 TO 5]`, `depth`, `volume`. The whole build in "
                    t"blocks, not the door opening."
                ),
            ),
            _entry(
                tr(t"search-reference-label-credit = Creator and version"),
                md_tr(t'search-reference-credit = `creator:Steve`, `version:"Java 1.20"`'),
            ),
            _entry(
                tr(t"search-reference-label-tags = Restrictions, patterns and tags"),
                md_tr(
                    t'search-reference-tags = `restriction:observerless`, `pattern:"full seamless"`, `tag:`. '
                    t"Quote names with spaces."
                ),
            ),
            _entry(
                tr(t"search-reference-label-dates = Dates"),
                md_tr(
                    t"search-reference-dates-utc = `completion_at>=2025-01-01`. Also `created_at` (submitted) and "
                    t"`updated_at`. A date covers that whole day in UTC, so ranges include their last day."
                ),
            ),
        )
    if hint := baseline_search_hint():
        fields += (ui.paragraph(hint),)
    examples = RECORD_EXAMPLES if records else BUILD_EXAMPLES
    example_nodes = (
        ui.paragraph(
            Text.join(
                "\n\n",
                (md_tr(t"search-reference-example-description = **{title}** — `{query}`") for title, query in examples),
            )
        ),
        ui.actions(
            *(
                ui.action(title, partial(apply_example, query), key=f"example-{index}")
                for index, (title, query) in enumerate(examples)
            ),
            key="example-actions",
            overflow="menu",
        ),
    )
    return widgets.Tabs(
        (
            widgets.Tab(
                "fields",
                tr(t"search-reference-fields = What you can search"),
                ui.section(_reference(fields), title=ui.heading(tr(t"search-reference-fields = What you can search"))),
            ),
            widgets.Tab(
                "examples",
                tr(t"search-reference-examples = Examples"),
                (
                    ui.note(
                        tr(
                            t"search-reference-example-reset = Running an example replaces your current query, "
                            t"type buttons and sort."
                        )
                    ),
                    *example_nodes,
                ),
            ),
            widgets.Tab(
                "syntax",
                tr(t"search-reference-syntax = Combining filters"),
                ui.section(
                    ui.paragraph(
                        Text.join(
                            "\n",
                            (
                                md_tr(
                                    t"search-reference-and = - Try a name, size and pattern together. "
                                    t"Use `AND` to require both words, as in `glass AND door`. Filters always apply."
                                ),
                                md_tr(
                                    t"search-reference-or = - `OR` matches either side. Group with brackets: "
                                    t"`(door OR extender) width<=5`."
                                ),
                                md_tr(
                                    t"search-reference-not = - `NOT` leaves matches out: "
                                    t"`door NOT restriction:observerless`."
                                ),
                                md_tr(
                                    t'search-reference-operators = - Quote phrases: `title:"vault door"`. Compare '
                                    t"numbers and dates with `<`, `<=`, `>`, `>=` or a range like `[3 TO 5]`."
                                ),
                                md_tr(
                                    t"search-reference-presence = - Use `volume IS SET` for a known volume or "
                                    t"`volume IS NOT SET` for a missing one."
                                ),
                                md_tr(t"search-reference-sort = - Order results with Sort, not in the query."),
                                tr(
                                    t"search-reference-empty = - No results? Remove filters one at a time. Filters "
                                    t"never reveal hidden builds."
                                ),
                            ),
                        )
                    ),
                    title=ui.heading(tr(t"search-reference-syntax = Combining filters")),
                ),
            ),
        ),
        key="search-reference",
        title=tr(t"catalogue-search-help = Search help"),
    )


def _entry(label: ui.TextLike, value: ui.TextLike) -> Fields:
    return ui.fields(ui.field(label, value))


@ui.offer(select(Stack).key("entries"))
def compact(entries: Stack[Any, Any]) -> ui.Offered:
    """Put the whole reference in one text block when its fields cost too many components."""
    lines: list[ui.TextLike] = []
    for entry in entries.children:
        if isinstance(entry, Paragraph):
            lines.append(entry.content)
        elif isinstance(entry, Fields):
            lines.extend(Text(t"{field.label}: {field.value}") for field in entry.fields)
    return ui.offered(ui.paragraph(Text.join("\n\n", lines), key="compact"), fidelity=ui.presentations.equivalent())


def _reference(entries: tuple[Fields | Paragraph, ...]) -> ui.LayoutNode[ComponentsV2Target]:
    return ui.styled(compact, ui.stack(*entries, key="entries"))
