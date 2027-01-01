"""Presentation helpers shared by the canonical build schematic workspace."""

from squid.bot.ui import truncate_display_text
from squid.core.builds.application.durations import TimeUnit
from squid.core.i18n import tr
from squid.core.schematics.application import RenderSkipReason, StoredSchematic
from squid.core.schematics.domain.models import SchematicFormat
from squid_i18n import Text, md_tr, text_link
from squid_ui.content.text import TextLike

WRITABLE_EXTENSIONS = {
    SchematicFormat.LITEMATIC: "litematic",
    SchematicFormat.SPONGE_SCHEM: "schem",
    SchematicFormat.MCSTRUCTURE: "mcstructure",
}
"""Formats the engine can write; legacy inputs remain read-only."""


def schematic_caption(
    width: int, height: int, length: int, *, filename: str | None = None, download_url: str | None = None
) -> tuple[Text, Text]:
    """Return the measured summary and its shorter name or download link."""
    label = truncate_display_text(" ".join(filename.split()), 100) if filename else ""
    if download_url is not None:
        name = text_link(label or tr(t"schematic-download-label = Download schematic"), download_url)
    else:
        name = Text(label)
    size = f"{width} \u00d7 {height} \u00d7 {length}"
    measurement = tr(t"schematic-caption-size = {size} blocks")
    return (Text(t"{name} · {measurement}") if name else measurement, name)


def _describe(stored: StoredSchematic, *, render_skip: RenderSkipReason | None = None) -> Text:
    """Render the analysis as a readable card body."""
    metrics = stored.analysis.metrics
    id = stored.build_id
    dimensions = metrics.dimensions
    size, _ = schematic_caption(
        dimensions.width, dimensions.height, dimensions.length, filename=stored.original_filename
    )
    volume = metrics.bounding_volume
    blocks = metrics.block_count
    states = metrics.palette_size
    lines: list[TextLike] = [
        md_tr(
            t"""
            schematic-build-measured-size =
                ### Schematic for build {id!s}
                {{ "*" }}*Measured size**: {size} (bounding volume {volume})
                {{ "*" }}*Non-air blocks**: {blocks}
                {{ "*" }}*Distinct block states**: {states}
            """,
        )
    ]
    if metrics.source_data_version is not None:
        version = metrics.source_data_version
        lines.append(md_tr(t"bot-submission-schematics-data-version = **Data version**: {version}"))
    if metrics.declared_author:
        author = metrics.declared_author
        lines.append(md_tr(t"bot-submission-schematics-declared-author = **Declared author**: {author}"))
    if (cycle := stored.door_cycle) is not None:
        x, y, z = cycle.uses[0].position
        unit = TimeUnit.for_timings((cycle.opening_time, cycle.closing_time))
        if cycle.opening_time is not None:
            opening = unit.text(cycle.opening_time)
            lines.append(md_tr(t"schematic-simulated-opening = **Simulated opening time**: {opening}"))
        if cycle.closing_time is not None:
            closing = unit.text(cycle.closing_time)
            lines.append(md_tr(t"schematic-simulated-closing = **Simulated closing time**: {closing}"))
        lines.append(md_tr(t"schematic-simulated-control = **Control used**: {x}, {y}, {z}"))
    if metrics.signs:
        text = " / ".join(sign.text.replace("\n", " ") for sign in metrics.signs[:5])
        lines.append(md_tr(t"bot-submission-schematics-signs = **Signs**: {text}"))
    if render_skip is not None:
        reason = render_skip.description
        lines.append(md_tr(t"bot-submission-schematics-no-preview = **No preview**: {reason}"))
    analyzer = stored.analysis.analyzer_version
    lines.append(
        md_tr(
            t"schematic-block-count-disclaimer = Read by {analyzer}. Block count is not "
            t"the Door Rules cumulative volume.",
        )
    )
    return Text.join("\n", lines)
